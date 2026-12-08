// v9.5.1: never an internal item number on a page (Ryan read "next: item 6" as the
// page's own numbering), and Alerts no longer gate remote control (Ryan: "alerts
// should not stop GC setup"): a reminder on the Remote control line, never a lock.
const RS = require('../../static/js/run_setup_logic.js');

const REMINDER = "No phone or computer gets alerts yet: you won't hear about a failed QC or a stuck run.";
const VIEW = { log: 'reading', found: true, names_match: true, reads: true, cs_name: 'D7096' };
const cl = (open, extra) => Object.assign({
    items: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => ({ item: n, done: !open.includes(n), blocked_by: null })),
    view: VIEW, trial: {} }, extra || {});

module.exports = (t) => {
    // Alerts gate neither the trial nor the switch
    t.eq(RS.TRIAL_NEEDS.includes(6), false);
    t.eq(RS.SWITCH_NEEDS.includes(6), false);
    t.eq(RS.trialView(cl([6, 9, 10]), Date.now()).canStart, true);

    // only Alerts open: the switch can be turned on, with the reminder and its link
    let v = RS.controlView(cl([6, 10]), false);
    t.eq([v.canChange, v.text], [true, 'Off · ready to turn on']);
    t.eq(v.reminder, { text: REMINDER, link: { text: 'Open Settings → Alerts', href: '/settings#alerts' } });
    t.eq(v.open, []);
    // on, Alerts still open: on, with the reminder; Alerts done: no reminder
    v = RS.controlView(cl([6]), true);
    t.eq([v.on, v.reminder && v.reminder.text], [true, REMINDER]);
    t.eq(RS.controlView(cl([]), true).reminder, null);

    // locked: exactly what is still open, each line by its title and part, with a link to it
    v = RS.controlView(cl([6, 8, 9, 10]), false);
    t.eq([v.canChange, v.text], [false, 'Off · unlocks when the rest is done']);
    t.eq(v.open.map(o => [o.title, o.part, o.href]), [
        ['Allowed at the PC', 'part 3, Run from the hub', '#control-allowed'],
        ['Each control tried once', 'part 3, Run from the hub', '#control-tried']]);
    t.eq(v.reminder, null);                                 // the lines it needs come first
    v = RS.controlView(cl([5, 10]), false);
    t.eq(v.open.map(o => [o.title, o.part, o.href]),
         [['QC check paired with LEM', 'part 2, Live status and alerts', '#live-qc']]);

    // the macro route: the server's rule decides (item 10's action), never the DDE-era
    // phase-0 check (GC-2 live, v9.5.0: every line done, the switch disabled)
    const four = (open, action) => {
        const c = cl(open, { fourSteps: true });
        c.items.find(i => i.item === 10).action = action;
        return c;
    };
    v = RS.controlView(four([10], 'control'), false, { phase0: false });
    t.eq([v.on, v.canChange, v.text], [false, true, 'Off · ready to turn on']);
    v = RS.controlView(four([10], null), false, { phase0: true });                 // the server says no
    t.eq(v.canChange, false);
    v = RS.controlView(four([], 'control'), true, { phase0: false });              // turned on (the admin API)
    t.eq([v.on, v.canChange, v.text], [true, true, 'On · turning it off stops control at once']);

    // "Meanwhile you can do …" names lines, never numbers
    const sm = { parts: [{ key: 'control', title: 'Run from the hub', available: true, complete: false, items: [
        { key: 'tray', n: 1, title: 'Tray and vials', done: false, state: 'do', blocked_by: null },
        { key: 'week', n: 3, title: 'A week of runs watched', done: false, state: 'do', blocked_by: null },
        { key: 'allowed', n: 4, title: 'Allowed at the PC', done: false, state: 'waits', blocked_by: 'log' }] }] };
    const m = RS.meanwhileText(sm, 'allowed');
    t.eq(m, 'Meanwhile you can do these: Tray and vials and A week of runs watched.');
    t.eq(/\bitems? \d/.test(m), false);
};
