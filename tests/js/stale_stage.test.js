// v10.1.1: the cards' tray line never shows a dead GC's last run status as fresh. It says
// "<GC>'s computer isn't reporting." while GCLive says that GC's agent isn't live, and it
// ages a status from its own polled_at on the hub's clock (server_now), never from when
// the page first saw it.
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
const RV = require('../../static/js/run_view.js');
global.GCRunView = RV;
const T = require('../../static/js/tray_logic.js');
const L = require('../../static/js/live.js');

module.exports = (t) => {
    const NOW = Date.parse('2026-12-07T21:00:00Z');
    const rs = { stage: 'Data capture', run_time_min: 6.3, run_time_at: '2026-12-07 20:58:50',
                 polled_at: '2026-12-07 20:58:50', expected_run_min: 11.6, vial: 9, seq_line: 9 };
    const view = { runs: [{ id: 1, position: 1, vial: 9, kind: 'sample', name: '26-1189', state: 'running' }] };
    const base = { summary: { sequence_id: 3, run_status: rs }, agentLive: true, name: 'GC-2',
                   serverNow: '2026-12-07T21:00:00-08:00', serverSeenAt: NOW, summarySeenAt: NOW, nowMs: NOW,
                   view, current: 9 };

    // the hub's clock against the GC's own polled_at (lab-local wall times): 70 s old
    t.eq(T.statusAgeS(rs, '2026-12-07T21:00:00-08:00', NOW, NOW), 70);
    t.eq(T.statusAgeS(rs, '2026-12-07T21:00:00-08:00', NOW, NOW + 5000), 75);
    t.eq([T.statusAgeS(rs, null, NOW, NOW), T.statusAgeS({ stage: 'x' }, '2026-12-07T21:00:00', NOW, NOW)], [null, null]);

    // a page opened now, a status polled 70 s ago: not fresh, and its timer counts from the poll
    const late = Object.assign({}, base, { serverNow: '2026-12-07T21:00:00-08:00' });
    const v = T.cardStage(late);
    t.eq(v.text, 'Data capture · 7:28 of about 11:36 · vial 9 (26-1189) · as of 1 min ago');
    t.eq(v.onVial.timer, '7:28');
    // the same status polled 20 s ago reads fresh (the 30 s heartbeat)
    t.eq(T.cardStage(Object.assign({}, base, { serverNow: '2026-12-07T20:59:10-08:00' })).text,
         'Data capture · 6:38 of about 11:36 · vial 9 (26-1189)');
    // no hub clock yet: from when the page saw it, as before
    t.eq(T.cardStage(Object.assign({}, base, { serverNow: null })).text, 'Data capture · 6:18 of about 11:36 · vial 9 (26-1189)');

    // the agent isn't live: no stage, no timer, no ring, no bar; the words say why
    const dead = T.cardStage(Object.assign({}, base, { agentLive: false }));
    t.eq(dead, { text: "GC-2's computer isn't reporting.", fraction: null, onVial: null });
    t.eq(T.cardStage(Object.assign({}, base, { agentLive: false, summary: { sequence_id: 3, start_stage: { n: 2, text: 'Writing the table', since_s: 5 } } })).text,
         "GC-2's computer isn't reporting.");
    // nothing to say: nothing said
    t.eq(T.cardStage(Object.assign({}, base, { agentLive: false, summary: { sequence_id: null } })), null);
    t.eq(T.cardStage(Object.assign({}, base, { summary: null })), null);
    // a start in stages still reads as before while the agent is live
    t.eq(T.cardStage(Object.assign({}, base, { summary: { sequence_id: 3, start_stage: { n: 2, text: 'Writing the table', since_s: 5 } } })).text,
         'Writing the table');

    // GCLive keeps the hub's clock (server_now) without calling it news
    let s = L.applyResponse(L.initialState(), { cursor: 'b:1', reset: true, server_now: '2026-12-07T13:00:00-08:00' }).state;
    t.eq(s.server_now, '2026-12-07T13:00:00-08:00');
    const r = L.applyResponse(s, { cursor: 'b:2', server_now: '2026-12-07T13:00:03-08:00' });
    t.eq([r.update, r.state.server_now], [null, '2026-12-07T13:00:03-08:00']);
};
