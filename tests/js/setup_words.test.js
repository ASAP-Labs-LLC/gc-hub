// v9.5.1: never an internal item number on a page (Ryan read "next: item 6" as the
// page's own numbering), and Alerts no longer gate remote control (Ryan: "alerts
// should not stop GC setup"): a reminder on the Remote control line, never a lock.
const RS = require('../../static/js/run_setup_logic.js');

const VIEW = { log: 'reading', found: true, names_match: true, reads: true, cs_name: 'D7096' };
const cl = (open, extra) => Object.assign({
    items: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => ({ item: n, done: !open.includes(n), blocked_by: null })),
    view: VIEW, trial: {} }, extra || {});

module.exports = (t) => {
    // Alerts gate neither the trial nor the switch
    t.eq(RS.TRIAL_NEEDS.includes(6), false);
    t.eq(RS.SWITCH_NEEDS.includes(6), false);
    t.eq(RS.trialView(cl([6, 9, 10]), Date.now()).canStart, true);

    // (the switch's open lines and the Alerts reminder: after the v9.5.1 hotfix's controlView)

    // "Meanwhile you can do …" names lines, never numbers
    const sm = { parts: [{ key: 'control', title: 'Run from the hub', available: true, complete: false, items: [
        { key: 'tray', n: 1, title: 'Tray and vials', done: false, state: 'do', blocked_by: null },
        { key: 'week', n: 3, title: 'A week of runs watched', done: false, state: 'do', blocked_by: null },
        { key: 'allowed', n: 4, title: 'Allowed at the PC', done: false, state: 'waits', blocked_by: 'log' }] }] };
    const m = RS.meanwhileText(sm, 'allowed');
    t.eq(m, 'Meanwhile you can do these: Tray and vials and A week of runs watched.');
    t.eq(/\bitems? \d/.test(m), false);
};
