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
    // v9.5.1 (Ryan: "alerts should not stop GC setup"): Alerts (6) recommended, never needed
    const TRIAL_NEEDS = [1, 2, 3, 4, 5, 7, 8];               // run_setup_rules.TRIAL_ITEMS
    const SWITCH_NEEDS = [1, 2, 3, 4, 5, 7, 8, 9];           // run_setup_rules.SWITCH_ITEMS
    const ALERTS_REMINDER = "No phone or computer gets alerts yet: you won't hear about a failed QC or a stuck run.";
    const ALERTS_LINK = { text: 'Open Settings → Alerts', href: '/settings#alerts' };
    const TRY_OPS = [['load-method', 'Load a method'], ['run-vial', 'Run one vial'],
                     ['pause', 'Pause before the next'], ['abort', 'Abort']];

    function itemTitle(n) { return TITLES[n] || ('Item ' + n); }

    /** v9.2 (spec §25): a run setup item as the setup page's line (GCUi's titles; item 2
        also needs the names to match), never "item <n>". */
    function lineTitle(n) {
        if (n === 2) return "ChemStation's log found (and its name matching the hub's)";
        const key = U.setupKey(n);
        return key ? U.setupItemTitle(key) : 'a setup line';
    }
    // a GC whose results LEM never reads: its QC line can't tick (part 2 doesn't count it;
    // remote control still needs it, so every line that waits for it says why)
    const HUB_ONLY_QC = "Not needed for live status. Remote control needs it, and it can't tick while LEM doesn't read this GC's results.";
    const HUB_ONLY_NOTE = " (it can't tick while LEM doesn't read this GC's results)";
    function linesText(list, view) {
        const hubOnly = !!(view && view.hub_only === true);
        return listText((list || []).map(n => lineTitle(n) + (n === 5 && hubOnly ? HUB_ONLY_NOTE : '')));
    }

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
        const word = s.split(/\s/)[0];
        // an acronym ("QC") or a mixed-case name ("ChemStation") keeps its capital
        if (/[A-Z]/.test(word.slice(1))) return s;
        return s ? s[0].toLowerCase() + s.slice(1) : s;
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
            bridgeLocked: str(b.bridge_locked),       // v9.0.1: the lock's reason, or null
            view: b.view && typeof b.view === 'object' && !Array.isArray(b.view) ? b.view : {},   // v9.2
            // v9.4 (spec §27), v9.5 (§28): part 3's lock (null: the GC Hub macro runs), its
            // reason and Help entry, and whether item 9 is the four phase-0 steps (DDE locked)
            controlLocked: str(b.control_locked),
            controlLock: lockOf(b.control_lock),
            fourSteps: Object.prototype.hasOwnProperty.call(b, 'control_locked') && !!str(b.bridge_locked),
        };
    }

    /** The hub's control_lock -> {reason, text, help} (help: the hub's own Help page only), or null. */
    function lockOf(l) {
        if (!l || typeof l !== 'object' || !str(l.text)) return null;
        return { reason: str(l.reason), text: str(l.text), help: helpHref(l.help) };
    }

    function helpHref(h) {
        return typeof h === 'string' && /^\/help#lock-[a-z-]{1,40}$/.test(h) ? h : null;
    }

    // ── v9.5 (spec §28): the GC Hub macro, part 3's first block ─────────────
    const MACRO_WORDS = { 'ok': 'running', 'not-installed': 'not installed in ChemStation',
        'installed-not-running': 'installed, restart ChemStation once', 'stopped': 'stopped',
        'offline': 'in an offline ChemStation session', 'stale': 'not answering', 'closed': 'ChemStation is closed',
        // v9.5.1: the minute after ChemStation opens, before the macro's first heartbeat
        'starting': 'starting\u2026 (it usually starts about 20 s after ChemStation opens)' };
    // locks installing can't help with: nothing can be asked of the GC's PC then
    const MACRO_NEEDS = ['not-reporting', 'agent-old', 'log-off'];
    const MACRO_ACTIONS = { check: 'Checking', install: 'Installing' };
    const RESTART_TEXT = 'Restart ChemStation once on {gc}, when no run is going: it starts the GC Hub macro from then on.';
    const CHECK_FRESH_MS = 15 * 60000;       // the hub's run_setup.CHECK_FRESH
    function INSTALL_SWITCH_TEXT(gc) {
        return 'Off until an admin turns it on. Even then, someone at ' + gc + ' must say Yes on its screen before anything changes.';
    }

    /** The view's macro and its last check/install -> {state, line, canAsk, why, checkLabel,
        installLabel, status (none|sent|done|refused|failed), text, lines, restart, restartText}. */
    function macroView(view, lock, gc, nowMs, allowed) {
        const v = view && typeof view === 'object' ? view : {};
        const state = Object.prototype.hasOwnProperty.call(MACRO_WORDS, v.macro) ? v.macro : null;
        const ver = str(v.macro_version);
        const pc = gc + "'s PC";
        const line = 'GC Hub macro on ' + gc + ': ' + (state ? MACRO_WORDS[state] + (state === 'ok' && ver ? ' (v' + ver + ')' : '')
                                                         : pc + " hasn't said yet");
        const out = { state, line, canAsk: true, canInstall: false, installWhy: '', why: '', checkLabel: 'Check ' + gc + ' first',
                      installLabel: (state === 'ok' ? 'Install again on ' : 'Install on ') + gc,
                      status: 'none', text: '', lines: [], restart: false,
                      restartText: RESTART_TEXT.replace('{gc}', gc) };
        if (lock && MACRO_NEEDS.includes(lock.reason)) {
            out.canAsk = false;
            out.why = lock.text;
        }
        const r = v.macro_setup && typeof v.macro_setup === 'object' ? v.macro_setup : null;
        if (!r) return out;
        const st = str(r.state);
        const doing = MACRO_ACTIONS[r.action] || 'Asking';
        if (!LIVE_STATES.includes(st)) out.checkLabel = 'Check ' + gc + ' again';
        out.lines = Array.isArray(r.lines) ? r.lines.map(x => String(x)) : [];
        if (LIVE_STATES.includes(st)) {
            out.status = 'sent';
            out.canAsk = false;
            out.text = doing + ': sent' + (r.issued_by ? ' by ' + r.issued_by : '') +
                       (r.issued_at ? ' ' + U.relTime(r.issued_at, nowMs) : '') + ', waiting for ' + pc + '.';
        } else if (st === 'done') {
            out.status = 'done';
            if (r.action === 'install') {
                out.text = 'Installed on ' + gc + '.';
                out.restart = state !== 'ok';
            } else {
                const at = Date.parse(str(r.finished_at) || '');
                const age = Number.isFinite(at) ? nowMs - at : Infinity;
                if (age > CHECK_FRESH_MS) {
                    out.text = pc + ' checked ' + U.relTime(r.finished_at, nowMs) +
                               ': a check counts for 15 minutes, so check again to install.';
                } else {
                    out.text = pc + ' checked: this is what installing would change.';
                    out.canInstall = out.canAsk && r.installable === true;  // Install after its check
                }
            }
        } else if (st === 'refused' || st === 'failed') {
            out.status = st;
            out.text = (st === 'refused' ? 'Refused: ' : 'It failed: ') + String(r.error || 'no reason given').replace(/\.$/, '') + '.';
        }
        if (out.canInstall && allowed === false) {
            out.canInstall = false;
            out.installWhy = 'Installing is off for ' + gc + ' until an admin turns on the switch beside it.';
        }
        return out;
    }

    // phase 0 decides these (spec §28); until then the safe choices stay
    const MACRO_MODES = [
        { value: 'cp', text: "ChemStation's own processor, after a no-op shows no dialog is open (safe)" },
        { value: 'direct', text: "The macro's own processor (only if phase 0 says so)" }];

    // GC-2 (phase 0): ChemStation writes its files in UTF-16 LE; whether it reads ANSI isn't known
    const MACRO_ENCODINGS = [
        { value: 'utf-16-le', text: 'UTF-16 LE, as ChemStation writes its own files (safe)' },
        { value: 'ansi', text: 'ANSI (only if phase 0 says ChemStation reads it)' }];

    /** The settings' macro_mode / macro_cp_guard / macro_cmd_encoding -> {mode, guard, encoding, safe}. */
    function macroSettingsView(s) {
        const mode = s && s.macro_mode === 'direct' ? 'direct' : 'cp';
        const guard = !(s && s.macro_cp_guard === false);
        const encoding = s && s.macro_cmd_encoding === 'ansi' ? 'ansi' : 'utf-16-le';
        return { mode, guard, encoding, safe: mode === 'cp' && guard && encoding === 'utf-16-le' };
    }

    // ── v9.4 (spec §27): the four phase-0 steps, run from Setup part 3 ──────
    const STEP_BUTTONS = ["Read ChemStation's sequence table", "Write a 2-line test table (doesn't run it)",
        'Run the 2-line test table — someone must be at the GC with vials 1 and 2 loaded',
        "Start it again and abort it during the blank, then put the lab's table back"];
    const BEFORE_STEP_2 = "Step 2 puts 2 test rows in place of ChemStation's sequence table, in ChemStation's memory only. " +
        "First the GC's PC reads the lab's table back, and it is kept in the agent's folder; it is put back after step 4, " +
        "or when you press Put the lab's table back. Nothing is ever saved to a sequence file, so the lab's sequence file " +
        'on disk is never changed.';
    const LIVE_STATES = ['pending', 'delivered', 'accepted'];

    // the table's columns in ChemStation's order (the hub's JSON sorts keys): the
    // agent's cmdbuild.KIND_GUESS order, then any other
    const COLUMN_ORDER = ['Vial', 'SampleName', 'Method', 'InjVial', 'Inj', 'SampleType', 'DataFilename', 'DataFile',
        'Comment', 'InjVolume', 'CalLevel', 'Amount', 'Multiplier', 'ISTDAmt', 'Dilution', 'SampleInfo', 'UpdateRF',
        'UpdateRT', 'Interval', 'CalLine'];

    function tableOf(result) {
        const rows = result && Array.isArray(result.rows) ? result.rows.filter(r => r && typeof r === 'object') : [];
        if (!rows.length) return null;
        const seen = [];
        for (const r of rows) for (const k of Object.keys(r)) if (!seen.includes(k)) seen.push(k);
        const columns = COLUMN_ORDER.filter(c => seen.includes(c)).concat(seen.filter(c => !COLUMN_ORDER.includes(c)));
        return { columns, rows: rows.map(r => columns.map(c => (r[c] === null || r[c] === undefined) ? '' : String(r[c]))) };
    }

    // ── v9.5.1: a step's progress while the GC's PC works on it ──────────────
    const SLOW_TEXT = "Taking longer than usual. ChemStation may be busy; nothing is wrong unless the GC's PC reports an error.";
    const TABLE_DISCLOSURE = 'Show the table';
    const WORKING_TEXT = "The GC's PC is working on it.";

    /** 5 -> "5 s", 65 -> "1 min 5 s", 600 -> "10 min". */
    function durationWords(sec) {
        const s = Math.max(0, Math.round(Number(sec) || 0));
        if (s < 60) return s + ' s';
        if (s >= 600) return Math.round(s / 60) + ' min';
        const m = Math.floor(s / 60), r = s % 60;
        return m + ' min' + (r ? ' ' + r + ' s' : '');
    }

    /** A step's usual time: 40 -> "about 40 s", 75 or 90 -> "about 1½ min", 165 -> "about 3 min". */
    function usualWords(sec) {
        const s = Math.max(0, Number(sec) || 0);
        if (s < 60) return 'about ' + Math.max(5, Math.round(s / 5) * 5) + ' s';
        const halves = Math.round(s / 30);
        const whole = Math.floor(halves / 2);
        return 'about ' + whole + (halves % 2 ? '½' : '') + ' min';
    }

    /** A step taken by the GC's PC: {text, timing, slow} from the hub's progress, the
        seconds since it took it (``running_s`` when the view was loaded, plus the time
        since: never the browser's clock against the hub's) and its usual time. */
    function progressWords(s, nowMs, loadedMs) {
        const ran = typeof s.running_s === 'number'
            ? s.running_s + Math.max(0, ((nowMs || 0) - (loadedMs || nowMs || 0)) / 1000) : null;
        const usual = typeof s.usual_s === 'number' && s.usual_s > 0 ? s.usual_s : null;
        const text = s.progress ? String(s.progress).replace(/\.$/, '') + '.' : WORKING_TEXT;
        const timing = ran === null ? null
            : durationWords(ran) + ' so far' + (usual ? '; usually ' + usualWords(usual) : '') + '.';
        const slow = ran !== null && usual !== null && ran > 2 * usual ? SLOW_TEXT : null;
        return { text, timing, slow };
    }

    /** The view's steps -> one card each: {n, label, status (done|sent|refused|failed|todo),
        text (plain words), timing and slow (v9.5.1: while the GC's PC works on it), summary
        (the table read back, in one line), rows ({columns, rows} of the table read back, or
        null), canRun (no step is out at the GC's PC now), needsPerson (3 and 4)}. */
    function stepsView(steps, nowMs, loadedMs) {
        const list = Array.isArray(steps) ? steps : [];
        const out = [1, 2, 3, 4].map(n => {
            const s = list.find(x => x && x.n === n) || { n };
            const state = str(s.state);
            const live = LIVE_STATES.includes(state);
            let status = s.done === true ? 'done' : 'todo';
            let text = 'Not done yet.';
            let timing = null, slow = null;
            if (state === 'accepted') {
                status = 'sent';
                const w = progressWords(s, nowMs, loadedMs);
                text = w.text;
                timing = w.timing;
                slow = w.slow;
            } else if (live) {
                status = 'sent';
                text = 'Sent' + (s.issued_by ? ' by ' + s.issued_by : '') +
                       (s.issued_at ? ' ' + U.relTime(s.issued_at, nowMs) : '') + ": waiting for the GC's PC.";
            } else if (state === 'refused' || state === 'failed') {
                status = s.done === true ? 'done' : state;
                text = (state === 'refused' ? 'Refused: ' : 'It failed: ') + String(s.error || 'no reason given').replace(/\.$/, '') + '.';
            } else if (s.done === true) {
                const who = s.by ? 'Done by ' + s.by : 'Done';
                const gcp = s.person ? ', with ' + s.person + ' at the GC' : '';
                text = who + gcp + (s.at ? ', ' + U.relTime(s.at, nowMs) : '') + '.' + (s.detail ? ' ' + s.detail : '');
            }
            const r = s.result && typeof s.result === 'object' ? s.result : null;
            if (r && Array.isArray(r.missing_columns) && r.missing_columns.length) {
                text += " ChemStation's table has no column " + r.missing_columns.join(', ') + '.';
            }
            return { n, label: STEP_BUTTONS[n - 1], status, text, timing, slow,
                     summary: typeof s.summary === 'string' && s.summary ? s.summary : null,
                     rows: tableOf(r), needsPerson: n >= 3, canRun: false };
        });
        const busy = out.some(s => s.status === 'sent');
        for (const s of out) s.canRun = !busy;
        return out;
    }

    /** The view's restore (the lab's table put back) -> {text, status} (v9.5.1: and, while
        the GC's PC works on it, timing and slow). */
    function restoreView(r, nowMs, loadedMs) {
        if (!r || typeof r !== 'object') return { text: '', status: 'none' };
        const state = str(r.state);
        if (state === 'accepted') return Object.assign({ status: 'sent' }, progressWords(r, nowMs, loadedMs));
        if (LIVE_STATES.includes(state)) return { text: "Sent: waiting for the GC's PC.", status: 'sent' };
        if (state === 'done') return { text: str(r.detail) || "The lab's table is back.", status: 'done' };
        return { text: (state === 'refused' ? 'Refused: ' : 'It failed: ') + String(r.error || 'no reason given').replace(/\.$/, '') + '.',
                 status: state || 'failed' };
    }

    /** v10.3: true when the Setup page should show "Reset kept table" beside
        "Put the lab's table back" — either a restore failed/was refused, or
        Step 2's latest message says an earlier backup hasn't been put back
        (even if Step 2 already passed earlier so its status stayed 'done'). */
    function canResetKeptTable(steps, rv) {
        if (rv && (rv.status === 'refused' || rv.status === 'failed')) return true;
        const s2 = Array.isArray(steps) ? steps[1] : null;
        return !!(s2 && typeof s2.text === 'string' && /hasn't been put back|Put the lab's table back/i.test(s2.text));
    }

    /** Item 1's switch {on, disabled, label}: while the bridge is locked (v9.0.1) it is off
        and can't be changed, whatever a saved row says; else it shows the saved setting. */
    function bridgeSwitchView(cl, settings) {
        if (cl && cl.bridgeLocked) return { on: false, disabled: true, label: 'Bridge off · locked' };
        const on = !!settings && settings.bridge_enabled === true;
        return { on, disabled: false, label: on ? 'Bridge on' : 'Bridge off' };
    }

    /** v9.1 (spec §24): item 1 while the DDE bridge is locked, the "Read ChemStation's
        log" switch: it shows the saved log_bridge. */
    const LOG_EXPLAIN = "The GC PC reads ChemStation's own log file. Nothing is ever sent to ChemStation, and remote control stays off.";
    function logSwitchView(settings) {
        const on = !!settings && settings.log_bridge === true;
        return { on, disabled: false, label: on ? "Reading ChemStation's log" : "Not reading ChemStation's log" };
    }

    function _find(items, n) { return (items || []).find(i => i.item === n) || null; }
    function _missing(items, needs) { return needs.filter(n => !(_find(items, n) || {}).done); }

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
        if (item.who === 'automatic') {
            const rel = Number.isFinite(checkedAtMs) ? U.relTime(new Date(checkedAtMs).toISOString(), nowMs) : '';
            return 'checked ' + (rel || 'just now');
        }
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

    // phase 0 (integration review): the hub refuses item 9's tick, the trial and the switch
    // (409) until the GC PC's status block says the vial variable and abort work
    const PHASE0_WHY = "Waits for the supervised test at the GC's computer";
    function phase0Ok(block) {
        return !!(block && block.vial_supported === true && block.abort_supported === true);
    }
    const phase0Blocks = (opts) => !!opts && opts.phase0 === false;

    /** A person's tick (items 7 and 9): {label, disabled, why}. Item 9's tick waits for
        phase 0 (opts.phase0 false); unticking never waits. */
    function tickView(item, opts) {
        const label = item.done ? 'Untick' : (item.item === 9 ? 'Each one worked · tick it' : 'They match · tick it');
        const wait = !item.done && item.item === 9 && phase0Blocks(opts);
        return { label, disabled: wait, why: wait ? PHASE0_WHY : '' };
    }

    /** Item 9's trial line and whether "Start a 60-minute trial" is allowed (items 1–8,
        and phase 0 when opts.phase0 is given). */
    function trialView(cl, nowMs, opts) {
        const t = cl.trial;
        if (t.open) {
            const who = U.actorName(t.by);
            return { open: true, canStart: false, text: 'Trial open · ' + trialCountdown(t.until, nowMs) + (who ? ' · started by ' + who : ''), why: '' };
        }
        if (phase0Blocks(opts)) return { open: false, canStart: false, text: 'No trial running.', why: PHASE0_WHY };
        const missing = _missing(cl.items, TRIAL_NEEDS);
        return { open: false, canStart: missing.length === 0, text: 'No trial running.', why: missing.length ? 'Needs: ' + linesText(missing, cl.view) : '' };
    }

    /** The lines remote control still needs, as the page shows them: [{item, title, part,
        href}] (v9.5.2: never "item <n>"; href is the line's anchor). */
    function openLines(cl) {
        return _missing(cl.items, SWITCH_NEEDS).map(n => {
            const href = U.setupAnchor(n, cl.view);
            return { item: n, title: lineTitle(n), href,
                     part: href.indexOf('#live-') === 0 ? 'part 2, Live status and alerts' : 'part 3, Run from the hub' };
        });
    }

    /** Item 10's switch: {on, canChange, text, open (the lines still needed, while it is
        locked), reminder ({text, link} while no device has tested alerts and it is on or
        can be turned on: never a lock)}. Turning it off is always allowed. On the macro
        route (cl.fourSteps) the server decides, with no rule here: item 10's action
        "control" (v9.5.1's hotfix: GC-2's switch stayed disabled on the DDE-era phase-0
        check while the server allowed it). The DDE route keeps its own rule (phase 0,
        opts.phase0, and the lines it needs). */
    function controlView(cl, controlEnabled, opts) {
        const alertsOpen = !(_find(cl.items, 6) || {}).done;
        const remind = () => (alertsOpen ? { text: ALERTS_REMINDER, link: ALERTS_LINK } : null);
        if (controlEnabled) {
            // on, but a control item has gone back to not done: the server holds every go
            const held = _missing(cl.items, CONTROL_ITEMS);
            if (held.length) {
                return { on: true, canChange: true, text: 'On, but held: ' + linesText([held[0]], cl.view) + " isn't done",
                         open: [], reminder: remind() };
            }
            return { on: true, canChange: true, text: 'On · turning it off stops control at once', open: [], reminder: remind() };
        }
        const open = openLines(cl);
        const ready = { on: false, canChange: true, text: 'Off · ready to turn on', open: [], reminder: remind() };
        if (cl.fourSteps === true) {
            const ten = _find(cl.items, 10);
            if (ten && ten.action === 'control') return ready;
            return { on: false, canChange: false, reminder: null, open,
                     text: open.length || !(ten && ten.detail) ? 'Off · unlocks when the rest is done' : 'Off · ' + lowerFirst(ten.detail) };
        }
        if (phase0Blocks(opts)) return { on: false, canChange: false, text: 'Off · ' + PHASE0_WHY[0].toLowerCase() + PHASE0_WHY.slice(1),
                                         open, reminder: null };
        if (open.length) return { on: false, canChange: false, text: 'Off · unlocks when the rest is done', open, reminder: null };
        return ready;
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
        // the agent's sample-name rule: letters, digits, space, _ - . ; 1-40; no edge spaces
        if (!/^[A-Za-z0-9_.-](?:[A-Za-z0-9 _.-]{0,38}[A-Za-z0-9_.-])?$/.test(name)) {
            return { name, label: null,
                     text: "ChemStation's name for this GC ('" + name + "') can't be sent as is. " +
                           'Change it in ChemStation to use only letters, digits, spaces and _ - . (up to 40).' };
        }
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

    // ── v9.2 (spec §25): one Setup per GC ──────────────────────────────────
    // Each line of the setup page's parts 2 and 3 in plain words: what it is,
    // what you do (or "Nothing to do: ticks itself …") and its state, from the
    // run setup answer's view (run_setup_rules.view). Never the hub's internal
    // words (no ChemStation variable names, no "bridge", "block" or DDE).
    const ACQ_WORDS = { RUN: 'Running', POSTRUN: 'Finishing a run', NOTREADY: 'Not ready', INITIALIZING: 'Starting up',
                        ERROR: 'Error', POWEROFF: 'Off', RAWDATA: 'Saving data', STANDBY: 'Standby', INJECTING: 'Injecting' };
    /** ChemStation's state as a person says it: PRERUN with no sequence on is Ready. */
    function acqWord(acq, sequenceOn) {
        const a = String(acq || '');
        if (a === 'PRERUN') return sequenceOn ? 'Waiting to start a run' : 'Ready';
        if (ACQ_WORDS[a]) return ACQ_WORDS[a];
        return a ? a[0].toUpperCase() + a.slice(1).toLowerCase() : '';
    }

    const CONTROL_LOCKED = U.CONTROL_LOCKED;
    const RUN_MINUTES = 12;           // spec §24: a run on GC-2 takes 11.6 min (median)

    /** "Meanwhile you can do items 4 and 5.": while the line `key` waits (it ticks itself,
        or waits on another line), the lines of its part a person can do now (state 'do',
        not blocked, by the page's numbers); none: the next part with something to do.
        sm = GCUi.setupSummary(...). '' when the line can be done now. */
    function meanwhileText(sm, key) {
        const parts = sm && Array.isArray(sm.parts) ? sm.parts : [];
        const part = parts.find(p => (p.items || []).some(i => i.key === key));
        if (!part) return '';
        const it = part.items.find(i => i.key === key);
        if (it.done || (it.state === 'do' && !it.blocked_by)) return '';
        if (it.state === 'na') return '';
        // v9.5.1: the lines by name, never their numbers
        const can = part.items.filter(i => i.key !== key && i.key !== it.blocked_by && !i.done && i.state === 'do' && !i.blocked_by)
            .map(i => (U.setupItemTitle(i.key) !== String(i.key) ? U.setupItemTitle(i.key) : i.title || String(i.key)));
        if (can.length) return 'Meanwhile you can do ' + (can.length === 1 ? 'this: ' : 'these: ') + listText(can) + '.';
        const other = parts.find(p => p !== part && p.available && !p.complete && p.next && !p.next.waiting);
        return other ? 'Meanwhile you can carry on with ' + other.title + ': ' + other.next.title + '.' : '';
    }

    /** key (GCUi.LIVE_ITEMS / CONTROL_ITEMS: log, found, status, qc, alerts; tray, name,
        week, allowed, tried, on), ctx = {gc, view, done, locked} -> {title, text, link?}.
        link: {text, edit: true} (the GC's Edit details) or {text, href}. */
    function plainItem(key, ctx) {
        const c = ctx || {};
        const gc = c.gc || 'this GC';
        const pc = gc + "'s computer";
        const v = c.view && typeof c.view === 'object' ? c.view : {};
        const done = c.done === true;
        const locked = c.locked !== false;
        const title = U.setupItemTitle(key, gc);
        switch (key) {
        case 'log': {
            if (!locked) {
                return { title: 'Connect to ChemStation',
                         text: done ? 'On. ' + pc + " reads ChemStation's status." : 'Lets the hub see what ' + gc + ' is doing. Turn it on here.' };
            }
            const words = {
                off: 'Lets the hub see what ' + gc + ' is doing. Turn it on here.',
                waiting: 'On. Nothing to click: ' + pc + ' starts reading the log at its next check-in, usually within a minute.',
                'old-agent': 'On, but ' + gc + "'s agent is too old to read it: update the agent on " + pc + ' (v9.1 or later).',
                stale: 'On, but ' + pc + ' last reported ' + (v.log_minutes === null || v.log_minutes === undefined ? 'a while' : v.log_minutes + ' min') +
                       ' ago. Check that it is on and connected.',
                'not-found': 'On, but ' + pc + " can't read it: " + String(v.log_why || "ChemStation's log isn't there").replace(/\.$/, '') + '.',
                reading: 'On. ' + pc + " is reading ChemStation's log.",
            };
            return { title, text: words[v.log] || words.off };
        }
        case 'found': {
            if (!locked) {
                return { title: 'ChemStation found', text: done ? 'Done: ' + pc + ' found ChemStation.'
                    : 'Nothing to click. This ticks itself once ' + pc + ' finds ChemStation.' };
            }
            if (done) return { title, text: 'Done: ' + pc + " found ChemStation's log." };
            if (!v.log || v.log === 'off') {
                return { title, text: 'Nothing to click. This ticks itself once the switch above is on and ' + pc + " finds ChemStation's log." };
            }
            const now = v.log === 'not-found' && v.log_why ? ' Right now: ' + String(v.log_why).replace(/\.$/, '') + '.' : '';
            return { title, text: 'Nothing to click. This ticks itself a few seconds after ' + pc + " finds ChemStation's log " +
                                  '(ChemStation must be open on ' + gc + ').' + now };
        }
        case 'status': {
            if (done) return { title, text: 'Done: the hub saw a run start and finish on ' + gc + '.' };
            // Ryan got stuck here: say exactly what makes it tick (never a QC sample's name: it rotates)
            const how = 'Nothing to click. Run anything on ' + gc + ' the usual way in ChemStation (the QC sample is a good choice). ' +
                        'This ticks itself a few minutes after that run finishes (a run takes about ' + RUN_MINUTES + ' minutes).';
            if (v.found !== true) return { title, text: how + " Waiting for ChemStation's log to be found first." };
            const word = v.acq_status ? acqWord(v.acq_status, v.sequence_on === true) : '';
            const running = ['RUN', 'POSTRUN', 'INJECTING'].includes(v.acq_status);
            return { title, text: how + (running ? ' Waiting for the run to finish' : ' Waiting for a run to start and finish') +
                                  (word ? '; right now ChemStation says ' + word + '.' : '.') };
        }
        case 'qc': {
            const machine = v.lem_title ? ' (' + v.lem_title + ')' : '';
            if (done) return { title, text: "Done: the hub judges every QC against LEM's limits" + machine + '.' };
            // ruling: remote control still needs the pairing, so never a plain "Not needed"
            if (v.hub_only === true) return { title, text: HUB_ONLY_QC };
            if (v.lem_set === true && v.lem_unreachable === true) {
                return { title, text: "LEM can't be reached right now; this ticks once it answers." };
            }
            if (v.lem_set !== true) {
                return { title, text: 'First pick ' + gc + "'s LEM machine in Edit details. Then, if the hub asks, pair each of LEM's QC tests with its result here.",
                         link: { text: 'Edit details', edit: true } };
            }
            if (v.qc_named !== true) return { title, text: 'LEM has no QC sample for ' + gc + "'s machine" + machine + ' yet. Add one in LEM; this ticks itself once LEM names it.' };
            const differs = Array.isArray(v.differs) ? v.differs : [];
            if (differs.length) {
                const pairs = (Array.isArray(v.pairs) ? v.pairs : []).filter(x => x && x.test)
                    .map(x => x.test + ' → ' + (x.column || 'choose one'));
                return { title, text: "Pair each of LEM's QC tests with its result below, then press Save columns" +
                                      (pairs.length ? ': ' + pairs.join(', ') : '') + '.' };
            }
            const n = Number.isInteger(v.targets) ? v.targets : 0;
            return { title, text: 'Nothing to click. Run the QC sample on ' + gc + ' the usual way; this ticks itself once LEM and the hub both have its result (' +
                                  (v.matched || 0) + ' of ' + n + ' test' + (n === 1 ? '' : 's') + ' matched so far).' };
        }
        case 'alerts':
            if (done) return { title, text: 'Done: a computer or phone has alerts on and a test reached it. Turn alerts on for more in Settings → Alerts.' };
            return { title, text: 'Turn alerts on for this computer or phone in Settings → Alerts, then Send test.',
                     link: { text: 'Open Settings → Alerts', href: '/settings#alerts' } };
        case 'name': {
            if (done) return { title, text: 'Done: ChemStation and the hub both call it ' + (v.cs_name || gc) + '.' };
            if (!v.cs_name) return { title, text: 'Nothing to click: this is checked once ' + pc + " reads ChemStation's log." };
            return { title, text: "ChemStation calls this GC '" + v.cs_name + "', but the hub would send '" + (v.hub_name || gc) +
                                  "', so its computer would refuse vials. Use ChemStation's name here, or rename it in ChemStation." };
        }
        case 'tray':
            return { title, text: 'Tell the hub which vials hold the Blank, QC and CAL, and ' + gc + "'s default method." + (done ? ' Saved.' : ' Not saved yet.') };
        case 'week':
            if (done) return { title, text: "Done: someone compared the timeline with ChemStation's logbook and ticked it." };
            return { title, text: "Compare a week of the hub's timeline with ChemStation's logbook, then tick it. So far: " +
                                  (v.days || 0) + ' day' + (v.days === 1 ? '' : 's') + ' and ' + (v.starts || 0) + ' run' + (v.starts === 1 ? '' : 's') + '.' };
        case 'allowed':
            if (done) return { title, text: 'Done: remote control is allowed at ' + pc + '.' };
            if (v.consent === true) {
                // allowed at the PC; what's missing is the hub hearing it (item 8 needs item 1)
                return { title, text: 'Allow remote control is on at ' + pc + '. Nothing to click here: this ticks once ' + pc +
                                      " reads ChemStation's log (Read ChemStation's log, part 2)." };
            }
            return { title, text: 'Someone at ' + pc + " turns on Allow remote control in the agent's tray icon." +
                                  (v.consent === false ? '' : ' ' + pc + " hasn't said yet.") };
        case 'tried':
            if (c.fourSteps === true) {            // v9.4/v9.5: the four phase-0 steps, from here
                const t9 = 'The four remote-control steps, with someone at the GC';
                if (done) return { title: t9, text: 'Done: all four steps worked on ' + gc + '.' };
                return { title: t9, text: 'Run these four steps from here, in order, once the GC Hub macro runs on ' + gc +
                                          '. Steps 3 and 4 need someone at ' + gc +
                                          ' with vials 1 and 2 loaded (the Blank and the QC sample), named when you press them.' };
            }
            if (done) return { title, text: 'Done: each control was tried once.' };
            return { title, text: 'With someone at ' + pc + ', try each control once in a 60-minute trial, then tick it.' };
        case 'on':
            if (done) return { title, text: 'On: the hub may start ' + gc + "'s vials." };
            return { title, text: 'Lets the hub start ' + gc + "'s vials. It unlocks when everything above is done." };
        default:
            return { title: String(key), text: '' };
        }
    }

    const api = {
        acqWord, plainItem, meanwhileText, CONTROL_LOCKED, RUN_MINUTES, lineTitle, linesText,
        TITLES, CONTROL_ITEMS, TRIAL_NEEDS, SWITCH_NEEDS, TRY_OPS, CS_NAME_LABEL, PHASE0_WHY, phase0Ok, tickView,
        itemTitle, listText, lowerFirst, typedMatches, fromChecklist, bridgeSwitchView, logSwitchView, LOG_EXPLAIN,
        itemStates, STEP_BUTTONS, BEFORE_STEP_2, stepsView, restoreView, canResetKeptTable, openLines, ALERTS_REMINDER,
        durationWords, usualWords, progressWords, SLOW_TEXT, TABLE_DISCLOSURE,
        macroView, macroSettingsView, MACRO_MODES, MACRO_ENCODINGS, MACRO_WORDS, lockOf, helpHref,
        INSTALL_SWITCH_TEXT,
        whoText, trialCountdown, trialView, controlView, tryRows, pairingRows, csNameView,
    };
    root.GCRunSetupLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
