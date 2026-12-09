// v10.1.1: the cards' tray line never shows a GC's last run status as fresh. It says
// "<GC>'s computer isn't reporting." while GCLive says that GC's agent isn't live, and it
// ages a run status by the hub's run_status.age_s (measured on the GC's own clock, plus
// the hub's own time since: cs_status.run_status_age_s) and this browser's time since it
// read it (read_at). No clock is ever compared with another: a GC whose clock is off by
// minutes reads exactly like one in step.
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
const RV = require('../../static/js/run_view.js');
global.GCRunView = RV;
const T = require('../../static/js/tray_logic.js');
const L = require('../../static/js/live.js');

const pad = (n) => String(n).padStart(2, '0');
const wall = (ms) => { const d = new Date(ms); return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) +
                                                     ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds()); };

module.exports = (t) => {
    const NOW = 1000000;                                 // this browser's clock: only differences matter
    const GC = Date.UTC(2026, 11, 8, 10, 0, 0);          // the GC's own clock when it read ChemStation
    const status = (skewS, ageS) => ({
        stage: 'Data capture', run_time_min: 6.3, run_time_at: wall(GC + skewS * 1000), polled_at: wall(GC + skewS * 1000),
        expected_run_min: 11.6, vial: 9, seq_line: 9, age_s: ageS, read_at: NOW });
    const view = { runs: [{ id: 1, position: 1, vial: 9, kind: 'sample', name: '26-1189', state: 'running' }] };
    const card = (rs, over) => T.cardStage(Object.assign({ summary: { sequence_id: 3, run_status: rs }, agentLive: true, name: 'GC-2',
                                                           summarySeenAt: NOW, nowMs: NOW, view, current: 9 }, over || {}));

    // the reviewer's skew probe: a live GC in step, 120 s / 90 s behind, 90 s / 120 s / 5 min /
    // a day ahead, each read 10 s ago: the same line (the hub measured the 10 s on the GC's own clock)
    const inStep = card(status(0, 10));
    t.eq(inStep.text, 'Data capture · 6:28 of about 11:36 · vial 9 (26-1189)');
    for (const skew of [-120, -90, 90, 120, 300, 86400]) t.eq(card(status(skew, 10)), inStep);
    t.eq(inStep.onVial.timer, '6:28');

    // a live agent that sent a status read 3 min before it sent it: 3 min old, never fresh,
    // and its timer freezes at the reading's own value (RT + GC-clock lag) instead of counting
    // up as if live — on both cards and the Run page
    const old = card(status(-90, 180));
    t.eq(old.text, 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189) · as of 3 min ago');
    t.eq(old.onVial.timer, '6:18');
    t.eq(old.fraction.toFixed(3), (378 / 696).toFixed(3));
    // 20 min later (with a 2 s GC-clock RT-to-poll lag): "as of" advances, timer stays frozen at 6:20
    const lagged = Object.assign(status(0, 1200), { run_time_at: wall(GC - 2000), polled_at: wall(GC) });
    t.eq(card(lagged).text, 'Data capture · 6:20 of about 11:36 · vial 9 (26-1189) · as of 20 min ago');
    t.eq(card(lagged, { nowMs: NOW + 300000 }).text, 'Data capture · 6:20 of about 11:36 · vial 9 (26-1189) · as of 25 min ago');
    t.eq(card(lagged, { nowMs: NOW + 300000 }).onVial.timer, '6:20');
    // the age ticks in the browser from when it was read (past 50 s, "as of" appears and timer freezes)
    t.eq(card(status(0, 10), { nowMs: NOW + 35000 }).text, 'Data capture · 7:03 of about 11:36 · vial 9 (26-1189)');
    t.eq(card(status(0, 10), { nowMs: NOW + 45000 }).text, 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189) · as of 55 s ago');
    // a summary with no age (an older hub): from when the page saw it, as before
    const noAge = Object.assign(status(0, 0), { age_s: undefined, read_at: undefined });
    t.eq(card(noAge).text, 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189)');

    // the agent isn't live: no stage, no timer, no ring, no bar; the words say why
    t.eq(card(status(0, 10), { agentLive: false }), { text: "GC-2's computer isn't reporting.", fraction: null, onVial: null });
    t.eq(T.cardStage({ summary: { sequence_id: 3, start_stage: { n: 2, text: 'Writing the table', since_s: 5 } }, agentLive: false,
                       name: 'GC-2', summarySeenAt: NOW, nowMs: NOW, view, current: 9 }).text, "GC-2's computer isn't reporting.");
    t.eq(T.cardStage({ summary: { sequence_id: null }, agentLive: false, name: 'GC-2', nowMs: NOW }), null);
    t.eq(T.cardStage({ summary: null, agentLive: true, name: 'GC-2', nowMs: NOW }), null);
    t.eq(T.cardStage({ summary: { sequence_id: 3, start_stage: { n: 2, text: 'Writing the table', since_s: 5 } }, agentLive: true,
                       name: 'GC-2', summarySeenAt: NOW, nowMs: NOW, view, current: 9 }).text, 'Writing the table');

    // the Run page's source carries the same age (GET /api/instruments/<id>/chemstation) and freezes past AGE_SHOWN_S
    const cs = RV.fromChemstation({ block: status(-90, 0), age_s: 25, live: true, run_status_age_s: 180 }, NOW);
    t.eq(cs.statusAgeS, 180);
    t.eq(RV.runStatusText(cs, NOW, () => '26-1189'), 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189) · as of 3 min ago');
    t.eq(RV.runStatusText(cs, NOW + 60000, () => '26-1189'), 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189) · as of 4 min ago');
    t.eq(RV.runStatusAgeS(cs, NOW + 2000), 182);
    t.eq(T.runProgress(cs, NOW + 60000).timer, '6:18');

    // GCLive: an age that moved on is not news (it moves every answer); a new stage is
    const a = { cursor: 'b:1', reset: true, chemstation: { gc2: { sequence_id: 3, run_status: { stage: 'Data capture', age_s: 10 } } } };
    const s1 = L.applyResponse(L.initialState(), a).state;
    t.eq(L.applyResponse(s1, { cursor: 'b:2', chemstation: { gc2: { sequence_id: 3, run_status: { stage: 'Data capture', age_s: 13 } } } }).update, null);
    t.eq(L.applyResponse(s1, { cursor: 'b:2', chemstation: { gc2: { sequence_id: 3, run_status: { stage: 'Post-run (processing the run)', age_s: 1 } } } }).update !== null, true);
    t.eq('serverNow' in L, false);
};
