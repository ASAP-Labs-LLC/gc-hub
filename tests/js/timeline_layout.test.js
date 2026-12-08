// v9.6: the Run page's timeline (GCRunView.timelineLayout): every run gets room for
// its minutes (at least minPx), runs never overlap, ticks never crowd, "now" sits in
// the run in flight, the next QC is flagged, and the page scrolls to the run in flight.
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
const RV = require('../../static/js/run_view.js');

const MIN = 60000;
const NOW = Date.parse('2026-12-07T18:00:00');
const run = (id, state, kind, extra) => Object.assign({ id, position: id, vial: id, name: '26-' + (1180 + id),
                                                        kind: kind || 'sample', state }, extra || {});

module.exports = (t) => {
    // 40 runs of 18 minutes: 8 ended, 1 running for 12 minutes, 31 waiting, QCs at 2, 12, 24, 40
    const runs = [];
    for (let i = 1; i <= 40; i++) {
        const kind = i === 1 ? 'blank' : ([2, 12, 24, 40].includes(i) ? 'qc' : 'sample');
        if (i <= 8) runs.push(run(i, 'ended', kind, { started_at: new Date(NOW - (9 - i) * 18 * MIN - 12 * MIN).toISOString(),
                                                      ended_at: new Date(NOW - (8 - i) * 18 * MIN - 12 * MIN).toISOString() }));
        else if (i === 9) runs.push(run(i, 'running', kind, { started_at: new Date(NOW - 12 * MIN).toISOString() }));
        else runs.push(run(i, 'waiting', kind));
    }
    const blocks = RV.timelineBlocks(runs, { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: false, lease: null });
    t.eq(blocks.map(b => b.text).slice(0, 4), ['Blank', 'QC', '26-1183', '26-1184']);
    t.eq(blocks.some(b => b.text === 'AF26'), false);
    const L = RV.timelineLayout(blocks, { nowMs: NOW, cycleMin: 18, pxPerMin: 2.4, minPx: 44 });
    const xs = blocks.map(b => L.items[b.id]);
    // every run gets room, none overlap, in order
    t.eq(xs.every(i => i.w >= 43), true);
    for (let i = 1; i < xs.length; i++) t.eq(xs[i].x >= xs[i - 1].x + xs[i - 1].w, true);
    t.eq(L.width >= xs[39].x + xs[39].w, true);
    // 18 minutes at 2.4 px a minute
    t.eq(xs[3].w, 44);                          // 43.2 px: the minimum
    t.eq(RV.timelineLayout(blocks, { nowMs: NOW, cycleMin: 18, pxPerMin: 4, minPx: 44 }).items[4].w, 72);
    // "now" sits inside the run in flight, 12 of its 18 minutes in
    const cur = L.items[9];
    t.eq(L.now > cur.x && L.now < cur.x + cur.w, true);
    t.eq(Math.abs(L.now - (cur.x + cur.w * 12 / 18)) <= 1, true);
    t.eq(L.focusX, cur.x);
    // the next QC is run 12, flagged with its time
    t.eq(L.nextQc.id, 12);
    t.eq(L.nextQc.x, L.items[12].x);
    t.eq(L.nextQc.text.startsWith('Next QC ~'), true);
    // ticks: in order, never closer than 64 px, with clock words
    t.eq(L.ticks.length > 3, true);
    for (let i = 1; i < L.ticks.length; i++) t.eq(L.ticks[i].x - L.ticks[i - 1].x >= 64, true);
    t.eq(/^\d{1,2}:\d{2} (am|pm)$/.test(L.ticks[0].text), true);

    // a run that took 3 minutes still gets the minimum; a long one gets its minutes
    const short = RV.timelineBlocks([run(1, 'ended', 'blank', { started_at: new Date(NOW - 10 * MIN).toISOString(),
                                                                ended_at: new Date(NOW - 7 * MIN).toISOString() }),
                                     run(2, 'ended', 'sample', { started_at: new Date(NOW - 7 * MIN).toISOString(),
                                                                 ended_at: new Date(NOW + 53 * MIN).toISOString() })],
                                    { nowMs: NOW, cycleMin: 18 });
    const SL2 = RV.timelineLayout(short, { nowMs: NOW, cycleMin: 18, pxPerMin: 2.4, minPx: 44 });
    t.eq([SL2.items[1].w, SL2.items[2].w], [44, 144]);
    // an hour's wait between two runs shows as a short gap, not an hour of track
    const wait = RV.timelineBlocks([run(1, 'ended', 'sample', { started_at: new Date(NOW - 200 * MIN).toISOString(),
                                                                ended_at: new Date(NOW - 180 * MIN).toISOString() }),
                                    run(2, 'ended', 'sample', { started_at: new Date(NOW - 60 * MIN).toISOString(),
                                                                ended_at: new Date(NOW - 40 * MIN).toISOString() })],
                                   { nowMs: NOW, cycleMin: 18 });
    const WL = RV.timelineLayout(wait, { nowMs: NOW, cycleMin: 18, pxPerMin: 2.4, minPx: 44 });
    t.eq(WL.items[2].x - (WL.items[1].x + WL.items[1].w) <= 3 + 24, true);
    // held: the waiting runs are marked held and still get their room after now
    const held = RV.timelineBlocks(runs.map(r => (r.state === 'running' ? Object.assign({}, r, { state: 'ended', ended_at: new Date(NOW - MIN).toISOString() }) : r)),
                                   { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: true, lease: null });
    t.eq(held.filter(b => b.held).length, 31);
    const HL = RV.timelineLayout(held, { nowMs: NOW, cycleMin: 18 });
    t.eq(HL.items[10].x > HL.items[9].x && HL.focusX === HL.now, true);
    // nothing at all
    t.eq(RV.timelineLayout([], { nowMs: NOW }), { width: 0, items: {}, now: null, ticks: [], nextQc: null, focusX: 0 });

    // review: a run that is starting (no start yet) after a long wait starts now, not at the last end
    const st = RV.timelineBlocks([run(1, 'ended', 'sample', { started_at: new Date(NOW - 70 * MIN).toISOString(),
                                                              ended_at: new Date(NOW - 52 * MIN).toISOString() }),
                                  run(2, 'starting', 'sample'), run(3, 'waiting')], { nowMs: NOW, cycleMin: 18 });
    const STL = RV.timelineLayout(st, { nowMs: NOW, cycleMin: 18, minPx: 48 });
    t.eq(STL.items[2].w, 48);
    t.eq(STL.now, STL.items[2].x);
};
