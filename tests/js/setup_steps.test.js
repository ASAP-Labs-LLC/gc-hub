// v9.4 (spec §27; Ryan 2026-12-04), v9.5 (spec §28): Setup part 3 opens once the
// GC Hub macro runs in ChemStation on the GC's PC (the hub's control_locked is
// null), and its "tried" line is the four phase-0 steps, run from here: each a
// button, steps 3 and 4 naming who is at the GC, the outcome in plain words and
// the table read back. The lock names its real reason and links its Help entry;
// part 3 says the macro's state and offers "Install on GC-x".
const RS = require('../../static/js/run_setup_logic.js');
const U = require('../../static/js/ui_logic.js');

const LOCK = 'Locked: DDE';
const VIEW = { log: 'reading', found: true, names_match: true, reads: true, cs_name: 'D7096' };
const items = (done) => [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => ({ item: n, done: done.includes(n), blocked_by: null }));
const step = (n, extra) => Object.assign({ n, title: 't' + n, flag: '--x', done: false, by: null, person: null, at: null,
    state: null, detail: null, error: null, result: null, issued_by: null, issued_at: null }, extra || {});

module.exports = (t) => {
    // ── part 3: the hub's control_locked decides (DDE's bridge_locked does not) ──
    const rs = (control_locked) => ({ items: items([1, 2, 3, 5, 6]), view: VIEW, bridge_locked: LOCK, control_locked });
    const agent = { last_seen: '2026-12-04T10:00:00Z' };
    const WHY = 'Remote control is locked: the GC Hub macro is installed but hasn\'t started: restart ChemStation once on the GC PC.';
    let sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: rs(WHY), agent });
    t.eq(sm.parts[2].available, false);
    t.eq(sm.parts[2].reason, WHY);
    t.eq(sm.parts[2].help, null);                    // no control_lock: no link
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', agent, runSetup: Object.assign(rs(WHY),
        { control_lock: { reason: 'not-restarted', text: WHY, help: '/help#lock-not-restarted' } }) });
    t.eq(sm.parts[2].help, '/help#lock-not-restarted');
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', agent, runSetup: Object.assign(rs(WHY),
        { control_lock: { reason: 'x', text: WHY, help: 'https://evil.example/' } }) });
    t.eq(sm.parts[2].help, null);                    // only the hub's own Help page
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: rs(null), agent });
    t.eq(sm.parts[2].available, true);
    t.eq(sm.parts[2].total, 6);
    // an older hub (no control_locked): DDE's lock keeps part 3 closed, as in v9.2
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: { items: items([1]), view: VIEW, bridge_locked: LOCK }, agent });
    t.eq(sm.parts[2].available, false);
    t.eq(sm.parts[2].reason, U.CONTROL_LOCKED);

    // ── fromChecklist ──
    const cl = RS.fromChecklist({ items: [], bridge_locked: LOCK, control_locked: null, view: { steps: [step(1)] } }, 0);
    t.eq(cl.controlLocked, null);
    t.eq(cl.controlLock, null);
    t.eq(cl.fourSteps, true);                        // the four steps, not the v9.0 trial
    t.eq(RS.fromChecklist({ items: [], bridge_locked: LOCK }, 0).fourSteps, false);
    const lk = RS.fromChecklist({ items: [], bridge_locked: LOCK, control_locked: WHY,
                                  control_lock: { reason: 'not-restarted', text: WHY, help: '/help#lock-not-restarted' } }, 0);
    t.eq(lk.controlLock, { reason: 'not-restarted', text: WHY, help: '/help#lock-not-restarted' });
    t.eq(RS.fromChecklist({ items: [], control_lock: { reason: 'x', text: 'y', help: 'javascript:alert(1)' } }, 0).controlLock.help, null);

    // ── the four buttons and their words ──
    t.eq(RS.STEP_BUTTONS, ["Read ChemStation's sequence table", "Write a 2-line test table (doesn't run it)",
        'Run the 2-line test table — someone must be at the GC with vials 1 and 2 loaded',
        'Start it again and abort it during the blank, then put the lab\'s table back']);
    const NOW = Date.parse('2026-12-04T10:10:00Z');
    let v = RS.stepsView([step(1, { done: true, by: 'Ryan', at: '2026-12-04T10:00:00Z', state: 'done',
                                   detail: "ChemStation's sequence table holds 2 rows.",
                                   result: { rows: [{ Vial: '1', SampleName: 'Blank' }, { Vial: '2', SampleName: 'AF26' }] } }),
                          step(2, { state: 'pending', issued_by: 'Ryan', issued_at: '2026-12-04T10:09:00Z' }),
                          step(3), step(4, { state: 'refused', error: 'remote control is off at this PC' })], NOW);
    t.eq(v.map(s => s.status), ['done', 'sent', 'todo', 'refused']);
    t.eq(v[0].text.startsWith('Done by Ryan'), true);
    t.eq(v[0].rows, { columns: ['Vial', 'SampleName'], rows: [['1', 'Blank'], ['2', 'AF26']] });
    t.eq(v[1].text, "Sent by Ryan 1 min ago: waiting for GC's PC.".replace("GC's", "the GC's"));
    t.eq(v[3].text, "Refused: remote control is off at this PC.");
    t.eq(v.map(s => s.canRun), [false, false, false, false]);      // one step at a time
    t.eq(v.map(s => s.needsPerson), [false, false, true, true]);
    v = RS.stepsView([step(1, { done: true, state: 'done' }), step(2), step(3), step(4)], NOW);
    t.eq(v.map(s => s.canRun), [true, true, true, true]);
    t.eq(v[1].label, "Write a 2-line test table (doesn't run it)");
    // before step 2, said plainly: the lab's table is kept and put back; no file is ever saved
    t.eq(/kept/.test(RS.BEFORE_STEP_2) && /put back/.test(RS.BEFORE_STEP_2) && /never/.test(RS.BEFORE_STEP_2), true);
    t.eq(/sequence file/.test(RS.BEFORE_STEP_2), true);
    // a column ChemStation lacks shows in the words
    v = RS.stepsView([step(1, { state: 'done', done: true, detail: 'x', result: { rows: [], missing_columns: ['DataFilename or DataFile'] } }), step(2), step(3), step(4)], NOW);
    t.eq(/DataFilename or DataFile/.test(v[0].text), true);
    // ChemStation's column order, whatever order the hub's JSON put the keys in
    v = RS.stepsView([step(1, { state: 'done', done: true, result: { rows: [{ SampleName: 'Blank', DataFilename: 'x', Vial: '1' }] } }),
                      step(2), step(3), step(4)], NOW);
    t.eq(v[0].rows.columns, ['Vial', 'SampleName', 'DataFilename']);

    // ── putting the lab's table back ──
    t.eq(RS.restoreView(null), { text: '', status: 'none' });
    t.eq(RS.restoreView({ state: 'done', detail: "Put the lab's table back: 3 rows, read back and compared." }).status, 'done');
    // v10.3: Reset kept table appears when restore was refused OR Step 2 says the
    // kept table hasn't been put back — even if Step 2 already passed earlier (status 'done')
    const s2RefusedAfterDone = RS.stepsView([
        step(1, { done: true, state: 'done' }),
        step(2, { done: true, state: 'refused', error: "The lab's table kept on 2026-12-08 hasn't been put back yet: press Put the lab's table back first" }),
        step(3), step(4),
    ], NOW);
    t.eq(s2RefusedAfterDone[1].status, 'done');
    t.eq(RS.canResetKeptTable(s2RefusedAfterDone, RS.restoreView(null)), true);
    t.eq(RS.canResetKeptTable([step(1), step(2)], RS.restoreView({ state: 'refused', error: "ChemStation's table has changed" })), true);
    t.eq(RS.canResetKeptTable([step(1), step(2)], RS.restoreView({ state: 'done', detail: 'ok' })), false);

    // ── the line's words while DDE is locked (the four steps over the macro) ──
    const p = RS.plainItem('tried', { gc: 'GC-2', view: {}, done: false, fourSteps: true });
    t.eq(p.title, 'The four remote-control steps, with someone at the GC');
    t.eq(/vials 1 and 2/.test(p.text), true);
    t.eq(/command line/.test(p.text), false);
    t.eq(RS.plainItem('tried', { gc: 'GC-2', done: true, fourSteps: true }).text, 'Done: all four steps worked on GC-2.');

    // ── the GC Hub macro in part 3: its state, Install on GC-x, the agent's words ──
    const mv = (view, lock, allowed) => RS.macroView(view, lock || null, 'GC-2', NOW, allowed !== false);
    let m = mv({ macro: 'ok', macro_version: '9.5.0' });
    t.eq(m.state, 'ok');
    t.eq(m.line, 'GC Hub macro on GC-2: running (v9.5.0)');
    t.eq(m.installLabel, 'Install again on GC-2');
    t.eq(m.canAsk, true);
    m = mv({ macro: 'not-installed' }, { reason: 'not-installed', text: 'x', help: '/help#lock-not-installed' });
    t.eq(m.line, 'GC Hub macro on GC-2: not installed in ChemStation');
    t.eq(m.installLabel, 'Install on GC-2');
    t.eq(m.checkLabel, 'Check GC-2 first');
    t.eq(m.canAsk, true);
    t.eq(m.canInstall, false);                      // the check (the dry run) comes first
    t.eq(mv({ macro: 'installed-not-running' }).line, 'GC Hub macro on GC-2: installed, restart ChemStation once');
    t.eq(mv({ macro: 'stale' }).line, 'GC Hub macro on GC-2: not answering');
    // v9.5.1: the minute after ChemStation opens, before the macro's first heartbeat
    t.eq(mv({ macro: 'starting' }).line, 'GC Hub macro on GC-2: starting\u2026 (it usually starts about 20 s after ChemStation opens)');
    t.eq(mv({ macro: 'closed' }).line, 'GC Hub macro on GC-2: ChemStation is closed');
    // nothing can be asked of a GC PC that doesn't report, or an agent older than v9.5
    for (const reason of ['not-reporting', 'agent-old', 'log-off']) {
        m = mv({ macro: null }, { reason, text: 'Remote control is locked: why.', help: '/help#lock-x' });
        t.eq(m.canAsk, false);
        t.eq(m.why, 'Remote control is locked: why.');
    }
    t.eq(mv({ macro: null }).line, "GC Hub macro on GC-2: GC-2's PC hasn't said yet");
    // a request out at the GC's PC: one at a time
    m = mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'pending', issued_by: 'Ryan', issued_at: '2026-12-04T10:09:00Z', lines: [] } });
    t.eq(m.status, 'sent');
    t.eq(m.canAsk, false);
    t.eq(m.text, "Checking: sent by Ryan 1 min ago, waiting for GC-2's PC.");
    // the check's words (what was found and what would change), then the install's
    const LINES = ['ChemStation: C:\\Chem32', '', 'Installing would add 3 lines to user.mac'];
    const JUST = '2026-12-04T10:08:00Z';                 // 2 minutes before NOW
    m = mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'done', lines: LINES, installable: true, finished_at: JUST } });
    t.eq(m.status, 'done');
    t.eq(m.lines, LINES);
    t.eq(m.text, 'GC-2\'s PC checked: this is what installing would change.');
    t.eq(m.restart, false);
    t.eq(m.canInstall, true);
    t.eq(m.checkLabel, 'Check GC-2 again');
    t.eq(mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'done', lines: LINES, installable: false, finished_at: JUST } }).canInstall, false);
    t.eq(mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'done', installable: true, finished_at: JUST } },
            { reason: 'agent-old', text: 'x', help: '/help#lock-agent-old' }).canInstall, false);
    // stage-2 review: a check counts for 15 minutes, and only where an admin allowed installing
    m = mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'done', lines: LINES, installable: true,
                                                    finished_at: '2026-12-04T09:50:00Z' } });
    t.eq(m.canInstall, false);
    t.eq(m.text, "GC-2's PC checked 20 min ago: a check counts for 15 minutes, so check again to install.");
    m = mv({ macro: 'not-installed', macro_setup: { action: 'check', state: 'done', lines: LINES, installable: true, finished_at: JUST } }, null, false);
    t.eq(m.canInstall, false);
    t.eq(m.installWhy, 'Installing is off for GC-2 until an admin turns on the switch beside it.');
    t.eq(RS.INSTALL_SWITCH_TEXT('GC-2'), 'Off until an admin turns it on. Even then, someone at GC-2 must say Yes on its screen before anything changes.');
    m = mv({ macro: 'installed-not-running', macro_setup: { action: 'install', state: 'done', installed: true,
             lines: LINES.concat(['Restart ChemStation once: it starts the GC Hub macro from then on.']) } });
    t.eq(m.text, 'Installed on GC-2.');
    t.eq(m.restart, true);
    t.eq(m.restartText, 'Restart ChemStation once on GC-2, when no run is going: it starts the GC Hub macro from then on.');
    t.eq(m.canInstall, false);
    t.eq(mv({ macro: 'ok', macro_setup: { action: 'install', state: 'done', installed: true, lines: [] } }).restart, false);
    m = mv({ macro: 'not-installed', macro_setup: { action: 'install', state: 'refused',
             error: 'Allow remote control is off at this PC (tray): a person at the GC PC turns it on' } });
    t.eq(m.status, 'refused');
    t.eq(m.text, 'Refused: Allow remote control is off at this PC (tray): a person at the GC PC turns it on.');
    m = mv({ macro: 'not-installed', macro_setup: { action: 'install', state: 'failed', error: "the GC Hub macro wasn't installed: ChemStation wasn't found" } });
    t.eq(m.text, "It failed: the GC Hub macro wasn't installed: ChemStation wasn't found.");

    // ── phase 0's two settings: the safe defaults until phase 0 decides ──
    t.eq(RS.macroSettingsView({}), { mode: 'cp', guard: true, encoding: 'utf-16-le', safe: true });
    t.eq(RS.macroSettingsView({ macro_mode: 'direct', macro_cp_guard: false }), { mode: 'direct', guard: false, encoding: 'utf-16-le', safe: false });
    t.eq(RS.macroSettingsView({ macro_cmd_encoding: 'ansi' }), { mode: 'cp', guard: true, encoding: 'ansi', safe: false });
    t.eq(RS.MACRO_MODES.map(o => o.value), ['cp', 'direct']);
    t.eq(RS.MACRO_ENCODINGS.map(o => o.value), ['utf-16-le', 'ansi']);
};
