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
    t.eq(RS.lowerFirst('ChemStation found'), 'ChemStation found');     // a mixed-case word stays
    t.eq(RS.lowerFirst('LabVision checked'), 'LabVision checked');
    t.eq(RS.lowerFirst('Try each control once'), 'try each control once');
    t.eq(RS.lowerFirst('A'), 'a');
    t.eq(RS.lowerFirst(''), '');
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
    // review fix: a reported name the sample-name rule refuses is not offered; say to change it in ChemStation
    for (const bad of ['GC#2', 'GC:2', 'x'.repeat(41), 'GC/2', "GC'2", 'Gäs 2']) {
        const v = RS.csNameView(it2, { inst_name: bad }, {}, 'GC-2');
        t.eq([v.name, v.label], [bad, null]);
        t.eq(v.text, "ChemStation's name for this GC ('" + bad + "') can't be sent as is. Change it in ChemStation to use only letters, digits, spaces and _ - . (up to 40).");
    }
    t.eq(RS.csNameView(it2, { inst_name: 'x'.repeat(40) }, {}, 'GC-2').label, "Use '" + 'x'.repeat(40) + "'");
    t.eq(RS.csNameView(it2, { inst_name: 'GC_2-b.1' }, {}, 'GC-2').label, "Use 'GC_2-b.1'");
    t.eq(RS.csNameView(it2, { inst_name: '' }, {}, 'GC-2'), null);
    // lane H's answer: trial null or {until, by}; trial_allowed, control_enabled and the cs_settings
    const withS = RS.fromChecklist({ items: [], trial: null, trial_allowed: true, control_enabled: true,
                                     settings: { tray_size: 100 } }, NOW);
    t.eq([withS.trialAllowed, withS.controlEnabled, withS.settings, withS.trial.open], [true, true, { tray_size: 100 }, false]);
    // v9.0.1: the bridge lock's reason (the hub's bridge_locked; null when unlocked or absent)
    const LOCK = 'Locked: reading ChemStation over DDE crashed it on GC-2 during phase 0 (Dec 3). ' +
                 'The bridge stays off until a safe way to read it is confirmed at the PC.';
    t.eq(RS.fromChecklist({ items: [], bridge_locked: LOCK }, NOW).bridgeLocked, LOCK);
    t.eq(RS.fromChecklist({ items: [], bridge_locked: null }, NOW).bridgeLocked, null);
    t.eq(RS.fromChecklist({ items: [], bridge_locked: true }, NOW).bridgeLocked, null);
    t.eq(cl.bridgeLocked, null);
    // item 1's switch: locked = off and disabled, whatever a saved row says
    const locked = RS.fromChecklist({ items: [], bridge_locked: LOCK }, NOW);
    t.eq(RS.bridgeSwitchView(locked, { bridge_enabled: true }), { on: false, disabled: true, label: 'Bridge off · locked' });
    t.eq(RS.bridgeSwitchView(locked, null), { on: false, disabled: true, label: 'Bridge off · locked' });
    t.eq(RS.bridgeSwitchView(withS, { bridge_enabled: true }), { on: true, disabled: false, label: 'Bridge on' });
    t.eq(RS.bridgeSwitchView(withS, { bridge_enabled: false }), { on: false, disabled: false, label: 'Bridge off' });
    t.eq(RS.bridgeSwitchView(null, null), { on: false, disabled: false, label: 'Bridge off' });
    // v9.1: while locked, item 1 is the "Read ChemStation's log" switch (spec §24)
    t.eq(RS.logSwitchView({ log_bridge: true }), { on: true, disabled: false, label: "Reading ChemStation's log" });
    t.eq(RS.logSwitchView({ log_bridge: false }), { on: false, disabled: false, label: "Not reading ChemStation's log" });
    t.eq(RS.logSwitchView(null), { on: false, disabled: false, label: "Not reading ChemStation's log" });
    t.eq(RS.LOG_EXPLAIN, "The GC PC reads ChemStation's own log file. Nothing is ever sent to ChemStation, and remote control stays off.");
    // a title the server left out comes from TITLES; junk items are dropped; order by number
    const odd = RS.fromChecklist({ items: [{ item: 2, done: 'yes' }, null, { item: 1, title: 'Bridge on', done: true }] }, NOW);
    t.eq(odd.items.map(i => [i.item, i.title, i.done]), [[1, 'Bridge on', true], [2, 'ChemStation found', false]]);
    t.eq([odd.done, odd.total], [1, 10]);
    // a trial with an end time in the future is open even if `open` is absent
    const until = iso(at(1, 15, 10));
    t.eq(RS.fromChecklist({ items: [], trial: { until, by: 'Ryan C (10.0.0.5)' } }, NOW).trial.open, true);
    t.eq(RS.fromChecklist({ items: [], trial: { until: iso(at(1, 13, 0)) } }, NOW).trial.open, false);
    t.eq(RS.fromChecklist({ items: [], trial: { open: false, until } }, NOW).trial.open, false);

    // ── v9.2 (spec §25): no "Run setup · 6 of 10" any more: every count is
    //    GCUi.setupSummary's, of what can be done now
    t.eq([RS.summaryText, RS.navText], [undefined, undefined]);

    // ── each item's glyph: done, the current one, blocked, waiting ────────
    t.eq(RS.itemStates(cl.items), { 1: 'done', 2: 'done', 3: 'done', 4: 'done', 5: 'done', 6: 'done',
                                    7: 'current', 8: 'waiting', 9: 'blocked', 10: 'blocked' });

    // ── who: a tick's name and time, "checked … ago" for derived items, else who does it ──
    t.eq(RS.whoText(cl.items[0], NOW, NOW), 'ticked by Ryan C · ' + U.clockTime(iso(at(1, 14, 10)), NOW));
    t.eq(RS.whoText(cl.items[1], NOW, NOW - 4000), 'checked just now');
    t.eq(RS.whoText(cl.items[1], NOW, NOW - 64000), 'checked 1 min ago');
    t.eq(RS.whoText(cl.items[7], NOW, NOW), 'the person at the PC');
    t.eq(RS.whoText(cl.items[1], NOW), 'checked just now');            // no read time: never throws
    t.eq(RS.whoText(cl.items[1], NOW, NaN), 'checked just now');

    // ── the trial: needs 1–8 (v9.2: named by the setup page's lines); open shows its countdown ──
    t.eq(RS.trialView(cl, NOW), { open: false, canStart: false, text: 'No trial running.',
                                  why: 'Needs: A week of runs watched and Allowed at the PC' });
    const ready = RS.fromChecklist(Object.assign({}, BODY, { items: BODY.items.map(i => (i.item <= 8 ? item(i.item, true) : i)) }), NOW);
    t.eq(RS.trialView(ready, NOW), { open: false, canStart: true, text: 'No trial running.', why: '' });
    const open = RS.fromChecklist(Object.assign({}, BODY, { trial: { open: true, until, by: 'Ryan C (10.0.0.5)', tries: {} } }), NOW);
    t.eq(RS.trialView(open, NOW), { open: true, canStart: false,
        text: 'Trial open · 42 min left (ends 3:10 pm) · started by Ryan C', why: '' });
    t.eq(RS.trialCountdown(iso(NOW + 30000), NOW), 'under a minute left');
    t.eq(RS.trialCountdown(iso(NOW - 1000), NOW), 'ended');
    t.eq(RS.trialCountdown(null, NOW), 'no end time');

    // ── item 10, the switch: locked until 1–9 are done ────────────────────
    // (v9.5.2: the lines still needed are listed by title, part and link; never Alerts)
    const pick = (v) => ({ on: v.on, canChange: v.canChange, text: v.text });
    const titles = (v) => v.open.map(o => o.title);
    t.eq(pick(RS.controlView(cl, false)), { on: false, canChange: false, text: 'Off · unlocks when the rest is done' });
    t.eq(titles(RS.controlView(cl, false)), ['A week of runs watched', 'Allowed at the PC', 'Each control tried once']);
    const nine = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i < 9)), done: 9, total: 10 }, NOW);
    t.eq(RS.controlView(nine, false), { on: false, canChange: true, text: 'Off · ready to turn on', open: [], reminder: null });
    t.eq(RS.controlView(nine, true), { on: true, canChange: true, text: 'On · turning it off stops control at once', open: [], reminder: null });
    // v9.5.1: the macro route (four steps): the DDE-era phase 0 flags never block the switch
    // (v9.5.2: the server decides there: item 10's action "control", as run_setup_rules sends it)
    const nineFour = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i < 9, i === 9 ? { action: 'control' } : {})), done: 9, total: 10,
                                        control_locked: null, bridge_locked: 'DDE stays locked' }, NOW);
    t.eq(nineFour.fourSteps, true);
    t.eq(pick(RS.controlView(nineFour, false, { phase0: false })), { on: false, canChange: true, text: 'Off · ready to turn on' });
    // the DDE route keeps its phase 0 rule
    t.eq(RS.controlView(nine, false, { phase0: false }).canChange, false);
    // still locked on the macro route until 1-9 are done
    const eightFour = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 8)), done: 9, total: 10,
                                         control_locked: null, bridge_locked: 'DDE stays locked' }, NOW);
    t.eq(RS.controlView(eightFour, false, { phase0: false }).canChange, false);
    const eight = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 8)), done: 9, total: 10 }, NOW);
    t.eq(titles(RS.controlView(eight, false)), ['Each control tried once']);
    // a GC LEM never reads: the switch names the QC line the same way, and why it can't tick
    const hubOnly = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 4)), done: 9, total: 10,
                                       view: { hub_only: true } }, NOW);
    t.eq(titles(RS.controlView(hubOnly, false)), ['QC check paired with LEM']);
    t.eq(RS.trialView(RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 4)), view: { hub_only: true } }, NOW),
                      NOW).why, "Needs: QC check paired with LEM (it can't tick while LEM doesn't read this GC's results)");
    // review fix: on, but a control item (1, 2, 3, 5, 8) has gone back to not done -> held, say which
    const held = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 7 && i !== 9)), done: 8, total: 10 }, NOW);
    t.eq(pick(RS.controlView(held, true)), { on: true, canChange: true,
        text: "On, but held: Allowed at the PC isn't done" });
    const held2 = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, ![1, 4].includes(i))), done: 8, total: 10 }, NOW);
    t.eq(RS.controlView(held2, true).text, "On, but held: ChemStation's log found (and its name matching the hub's) isn't done");
    t.eq(RS.lineTitle(5), 'QC check paired with LEM');
    t.eq(RS.lineTitle(42), 'a setup line');
    t.eq(RS.controlView(nine, true).text, 'On · turning it off stops control at once');

    // ── phase 0 (integration review): until the GC PC's status says the vial variable and
    //    abort work (vial_supported, abort_supported), item 9's tick, the trial and turning
    //    the switch on wait, and say why; turning it off and unticking never wait ──
    t.eq(RS.PHASE0_WHY, "Waits for the supervised test at the GC's computer");
    t.eq(RS.phase0Ok({ vial_supported: true, abort_supported: true }), true);
    t.eq(RS.phase0Ok({ vial_supported: true, abort_supported: false }), false);
    t.eq(RS.phase0Ok({ vial_supported: false, abort_supported: true }), false);
    t.eq(RS.phase0Ok(null), false);
    t.eq(RS.trialView(ready, NOW, { phase0: false }), { open: false, canStart: false, text: 'No trial running.', why: RS.PHASE0_WHY });
    t.eq(RS.trialView(ready, NOW, { phase0: true }).canStart, true);
    t.eq(RS.trialView(open, NOW, { phase0: false }).open, true);                         // an open trial can still end
    t.eq(pick(RS.controlView(nine, false, { phase0: false })),
        { on: false, canChange: false, text: "Off · waits for the supervised test at the GC's computer" });
    t.eq(RS.controlView(nine, true, { phase0: false }).canChange, true);                 // off is always allowed
    t.eq(RS.controlView(nine, false, { phase0: true }).canChange, true);
    const i9 = (done) => ({ item: 9, done, title: '', detail: '', who: '', blocked_by: null, action: null });
    t.eq(RS.tickView(i9(false), { phase0: false }), { label: 'Each one worked · tick it', disabled: true, why: RS.PHASE0_WHY });
    t.eq(RS.tickView(i9(false), { phase0: true }), { label: 'Each one worked · tick it', disabled: false, why: '' });
    t.eq(RS.tickView(i9(true), { phase0: false }), { label: 'Untick', disabled: false, why: '' });
    t.eq(RS.tickView({ item: 7, done: false }, { phase0: false }), { label: 'They match · tick it', disabled: false, why: '' });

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

    // ── v9.2 (spec §25): each part-2/3 line in plain words: what it is, what you do
    //    (or "Nothing to do: it ticks itself when …") and its state. Never the hub's
    //    internal words.
    const V = (over) => Object.assign({ log: 'off', log_minutes: null, log_why: null, found: false, names_match: false,
        cs_name: null, hub_name: 'GC-2', reads: false, acq_status: null, sequence_on: false, starts: 0, ends: 0, days: 0,
        lem_set: true, qc_named: true, targets: 5, matched: 0, differs: [], alerts_ready: false,
        settings_complete: false, consent: null }, over || {});
    const P = (key, view, extra) => RS.plainItem(key, Object.assign({ gc: 'GC-2', view: V(view), locked: true, done: false }, extra || {}));
    const BANNED = /ACQSTATUS|bridge|block|DDE|cs_inst_name/i;
    const said = [];
    const p = (key, view, extra) => { const out = P(key, view, extra); said.push(out.title + ' ' + out.text); return out; };

    // Read ChemStation's log (item 1, the switch)
    t.eq(p('log', {}), { title: "Read ChemStation's log", text: 'Lets the hub see what GC-2 is doing. Turn it on here.' });
    t.eq(p('log', { log: 'reading' }, { done: true }).text, "On. GC-2's computer is reading ChemStation's log.");
    t.eq(p('log', { log: 'waiting' }).text, "On. Nothing to click: GC-2's computer starts reading the log at its next check-in, usually within a minute.");
    t.eq(p('log', { log: 'old-agent' }).text, "On, but GC-2's agent is too old to read it: update the agent on GC-2's computer (v9.1 or later).");
    t.eq(p('log', { log: 'stale', log_minutes: 15 }).text, "On, but GC-2's computer last reported 15 min ago. Check that it is on and connected.");
    t.eq(p('log', { log: 'not-found', log_why: "ChemStation's log isn't there" }).text,
         "On, but GC-2's computer can't read it: ChemStation's log isn't there.");
    // ChemStation's log found (item 2, names aside): what makes it tick, and how
    t.eq(p('found', { log: 'waiting' }), { title: "ChemStation's log found",
         text: "Nothing to click. This ticks itself a few seconds after GC-2's computer finds ChemStation's log (ChemStation must be open on GC-2)." });
    t.eq(p('found', {}).text, "Nothing to click. This ticks itself once the switch above is on and GC-2's computer finds ChemStation's log.");
    t.eq(p('found', { log: 'not-found', log_why: "ChemStation's log isn't there" }).text,
         "Nothing to click. This ticks itself a few seconds after GC-2's computer finds ChemStation's log (ChemStation must be open on GC-2). " +
         "Right now: ChemStation's log isn't there.");
    t.eq(p('found', { log: 'reading', found: true }, { done: true }).text, "Done: GC-2's computer found ChemStation's log.");
    // Status shows right (item 3): Ryan got stuck here, so it says exactly what to do
    const RUN_IT = 'Nothing to click. Run anything on GC-2 the usual way in ChemStation (the QC sample is a good choice). ' +
                   'This ticks itself a few minutes after that run finishes (a run takes about 12 minutes).';
    t.eq(p('status', { log: 'reading', found: true, acq_status: 'PRERUN' }), { title: 'Status shows right',
         text: RUN_IT + ' Waiting for a run to start and finish; right now ChemStation says Ready.' });
    t.eq(p('status', { found: true, acq_status: 'RUN', sequence_on: true, starts: 1 }).text,
         RUN_IT + ' Waiting for the run to finish; right now ChemStation says Running.');
    t.eq(p('status', {}).text, RUN_IT + " Waiting for ChemStation's log to be found first.");
    t.eq(p('status', { reads: true }, { done: true }).text, 'Done: the hub saw a run start and finish on GC-2.');
    t.eq(RS.acqWord('PRERUN', false), 'Ready');
    t.eq(RS.acqWord('PRERUN', true), 'Waiting to start a run');
    t.eq(RS.acqWord('NOTREADY', false), 'Not ready');
    t.eq(RS.acqWord('POSTRUN', true), 'Finishing a run');
    t.eq(RS.acqWord('WEIRDSTATE', false), 'Weirdstate');
    // QC check paired with LEM (item 5): the concrete actions, in order
    const lem = p('qc', { lem_set: false });
    t.eq(lem, { title: 'QC check paired with LEM',
                text: "First pick GC-2's LEM machine in Edit details. Then, if the hub asks, pair each of LEM's QC tests with its result here.",
                link: { text: 'Edit details', edit: true } });
    t.eq(p('qc', { qc_named: false, lem_title: 'Agilent GC 2' }).text,
         "LEM has no QC sample for GC-2's machine (Agilent GC 2) yet. Add one in LEM; this ticks itself once LEM names it.");
    // the pairs come from the hub's pairing data (a differing test's matching column), never a fixed list
    t.eq(p('qc', { differs: ['IBP'], pairs: [{ test: 'IBP', column: 'D86 IBP' }, { test: '10% Recovery', column: 'D86 T10' },
                                             { test: 'FBP', column: null }] }).text,
         "Pair each of LEM's QC tests with its result below, then press Save columns: IBP → D86 IBP, 10% Recovery → D86 T10, FBP → choose one.");
    t.eq(p('qc', { matched: 2 }).text,
         'Nothing to click. Run the QC sample on GC-2 the usual way; this ticks itself once LEM and the hub both have its result ' +
         '(2 of 5 tests matched so far).');
    t.eq(p('qc', { matched: 5, lem_title: 'Agilent GC 2' }, { done: true }).text,
         "Done: the hub judges every QC against LEM's limits (Agilent GC 2).");
    // no dead ends: a GC LEM never reads, and LEM out of reach
    // (ruling: the control gate still needs the pairing, so never a plain "Not needed")
    t.eq(p('qc', { hub_only: true, lem_set: false }).text,
         "Not needed for live status. Remote control needs it, and it can't tick while LEM doesn't read this GC's results.");
    t.eq(p('qc', { lem_unreachable: true }).text, "LEM can't be reached right now; this ticks once it answers.");
    // Alerts set up (item 6)
    // v9.3 (spec §26): Web Push to each computer or phone; done when one has alerts on and a test reached it
    t.eq(p('alerts', {}), { title: 'Alerts set up',
                            text: 'Turn alerts on for this computer or phone in Settings → Alerts, then Send test.',
                            link: { text: 'Open Settings → Alerts', href: '/settings#alerts' } });
    t.eq(p('alerts', { alerts_ready: true }, { done: true }).text,
         'Done: a computer or phone has alerts on and a test reached it. Turn alerts on for more in Settings → Alerts.');

    // part 3: the name match is its own line (only matters for starting vials)
    t.eq(p('name', { names_match: true, cs_name: 'GC-2' }, { done: true }),
         { title: "ChemStation's name for GC-2 matches the hub's", text: 'Done: ChemStation and the hub both call it GC-2.' });
    t.eq(p('name', { cs_name: 'GC 3', hub_name: 'GC-3' }, { gc: 'GC-3' }).text,
         "ChemStation calls this GC 'GC 3', but the hub would send 'GC-3', so its computer would refuse vials. Use ChemStation's name here, or rename it in ChemStation.");
    t.eq(p('name', { cs_name: null }).text, "Nothing to click: this is checked once GC-2's computer reads ChemStation's log.");
    t.eq(p('tray', {}).title, 'Tray and vials');
    t.eq(p('tray', {}).text, "Tell the hub which vials hold the Blank, QC and CAL, and GC-2's default method. Not saved yet.");
    t.eq(p('tray', { settings_complete: true }, { done: true }).text, "Tell the hub which vials hold the Blank, QC and CAL, and GC-2's default method. Saved.");
    t.eq(p('week', { days: 8, starts: 40 }).text,
         "Compare a week of the hub's timeline with ChemStation's logbook, then tick it. So far: 8 days and 40 runs.");
    t.eq(p('week', { days: 1, starts: 1 }, { done: true }).text, "Done: someone compared the timeline with ChemStation's logbook and ticked it.");
    t.eq(p('allowed', { consent: false }).text, "Someone at GC-2's computer turns on Allow remote control in the agent's tray icon.");
    t.eq(p('allowed', { consent: null }).text, "Someone at GC-2's computer turns on Allow remote control in the agent's tray icon. GC-2's computer hasn't said yet.");
    t.eq(p('allowed', { consent: true }, { done: true }).text, "Done: remote control is allowed at GC-2's computer.");
    // allowed at the PC, but the hub can't use it yet: say what's actually missing
    t.eq(p('allowed', { consent: true, log: 'off' }).text,
         "Allow remote control is on at GC-2's computer. Nothing to click here: this ticks once GC-2's computer reads " +
         "ChemStation's log (Read ChemStation's log, part 2).");
    t.eq(p('tried', {}).text, "With someone at GC-2's computer, try each control once in a 60-minute trial, then tick it.");
    t.eq(p('tried', {}, { done: true }).text, 'Done: each control was tried once.');
    t.eq(p('on', {}).text, "Lets the hub start GC-2's vials. It unlocks when everything above is done.");
    t.eq(p('on', {}, { done: true }).text, "On: the hub may start GC-2's vials.");
    // the remote-control lock's reason is GCUi's one line
    t.eq(RS.CONTROL_LOCKED, U.CONTROL_LOCKED);
    // a later release that unlocks it: item 1 is the old switch, worded plainly
    t.eq(p('log', { log: null }, { locked: false }), { title: 'Connect to ChemStation', text: 'Lets the hub see what GC-2 is doing. Turn it on here.' });
    t.eq(p('log', { log: null }, { locked: false, done: true }).text, "On. GC-2's computer reads ChemStation's status.");
    t.eq(p('found', { log: null, found: true }, { locked: false, done: true }), { title: 'ChemStation found', text: "Done: GC-2's computer found ChemStation." });
    t.eq(p('found', { log: null }, { locked: false }).text, "Nothing to click. This ticks itself once GC-2's computer finds ChemStation.");
    // nothing a person reads uses the hub's internal words, or names a QC sample (it rotates)
    t.eq(said.filter(x => BANNED.test(x)), []);
    t.eq(said.filter(x => /AF26/.test(x)), []);

    // "Meanwhile you can do …": while a line waits (or is blocked), the other lines a person can
    // do now, from the summary's states and blocked_by (v9.5.1: by name, never a number)
    const line = (key, n, state, blocked_by, done) => ({ key, n, title: key, state, blocked_by: blocked_by || null, done: !!done });
    const part = (key, items, extra) => Object.assign({ key, title: key === 'live' ? 'Live status and alerts' : 'Results', available: true,
                                                        complete: false, items }, extra || {});
    const SM = { parts: [part('results', [], { complete: true }),
                         part('live', [line('log', 1, 'done', null, true), line('found', 2, 'done', null, true), line('status', 3, 'waits'),
                                       line('qc', 4, 'do'), line('alerts', 5, 'do')]),
                         part('control', [], { available: false })] };
    t.eq(RS.meanwhileText(SM, 'status'), 'Meanwhile you can do these: QC check paired with LEM and Alerts set up.');
    t.eq(RS.meanwhileText(SM, 'qc'), '');                       // a line you can do needs no "meanwhile"
    SM.parts[1].items[4] = line('alerts', 5, 'done', null, true);
    t.eq(RS.meanwhileText(SM, 'status'), 'Meanwhile you can do this: QC check paired with LEM.');
    SM.parts[1].items[3] = line('qc', 4, 'do', 'found');        // blocked: not offered
    t.eq(RS.meanwhileText(SM, 'status'), '');
    // nothing left to do in this part: the next part with something to do
    SM.parts[0] = part('results', [], { complete: false, next: { title: 'Set the calibration', waiting: false } });
    t.eq(RS.meanwhileText(SM, 'status'), 'Meanwhile you can carry on with Results: Set the calibration.');
    t.eq(RS.meanwhileText(SM, 'nope'), '');
    // a line's own blocker is not repeated as a "meanwhile" (its text already says so)
    const SB = { parts: [part('live', [line('log', 1, 'do'), line('found', 2, 'waits', 'log'), line('status', 3, 'waits', 'found'),
                                       line('qc', 4, 'waits'), line('alerts', 5, 'do')])] };
    t.eq(RS.meanwhileText(SB, 'found'), 'Meanwhile you can do this: Alerts set up.');
    t.eq(RS.meanwhileText(SB, 'status'), "Meanwhile you can do these: Read ChemStation's log and Alerts set up.");
    t.eq(RS.meanwhileText(null, 'status'), '');
    t.eq(RS.plainItem('nope', { gc: 'GC-2', view: V() }), { title: 'nope', text: '' });

    // fromChecklist keeps the view (and an absent one is {})
    t.eq(RS.fromChecklist({ items: [], view: { found: true } }, NOW).view, { found: true });
    t.eq(RS.fromChecklist({ items: [] }, NOW).view, {});
};
