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
        };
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
    const PHASE0_WHY = 'Waits for the phase 0 check at the GC PC';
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
        return { open: false, canStart: missing.length === 0, text: 'No trial running.', why: missing.length ? 'needs ' + listText(missing) : '' };
    }

    /** Item 10's switch: locked until 1–9 are done (and phase 0, opts.phase0); turning it
        off is always allowed. */
    function controlView(cl, controlEnabled, opts) {
        if (controlEnabled) {
            // on, but a control item has gone back to not done: the server holds every go
            const held = _missing(cl.items, CONTROL_ITEMS);
            if (held.length) {
                return { on: true, canChange: true, text: 'On, but held: item ' + held[0] + ' (' + itemTitle(held[0]) + ') is not done' };
            }
            return { on: true, canChange: true, text: 'On · turning it off stops control at once' };
        }
        if (phase0Blocks(opts)) return { on: false, canChange: false, text: 'Off · waits for the phase 0 check at the GC PC' };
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

    const api = {
        TITLES, CONTROL_ITEMS, TRIAL_NEEDS, SWITCH_NEEDS, TRY_OPS, CS_NAME_LABEL, PHASE0_WHY, phase0Ok, tickView,
        itemTitle, listText, lowerFirst, typedMatches, fromChecklist, bridgeSwitchView, logSwitchView, LOG_EXPLAIN,
        summaryText, navText, itemStates,
        whoText, trialCountdown, trialView, controlView, tryRows, pairingRows, csNameView,
    };
    root.GCRunSetupLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
