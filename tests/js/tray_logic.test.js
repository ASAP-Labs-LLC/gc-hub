// v9.6: the round sampler tray (static/js/tray_logic.js): ChemStation's layout,
// the turn to the injector, each vial's words and the tracker line.
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
const RV = require('../../static/js/run_view.js');
global.GCRunView = RV;
const T = require('../../static/js/tray_logic.js');

// a clock position (1..12, fractions allowed) of a point in SVG units (y down)
function clock(p) {
    const deg = Math.atan2(-p.y, p.x) * 180 / Math.PI;      // anticlockwise from 3 o'clock
    let h = 3 - deg / 30;
    while (h <= 0) h += 12;
    while (h > 12) h -= 12;
    return h;
}
const near = (a, b, tol) => Math.abs(a - b) <= (tol || 0.01);

module.exports = (t) => {
    // ── ChemStation's tray: 20 spokes of 5, vial 1 innermost, labels every 5 ──
    const g = T.geometry(100);
    t.eq(g.vials.length, 100);
    t.eq(g.spokes, 20);
    t.eq(g.step, 18);
    const v = (n) => g.vials[n - 1];
    t.eq([v(1).spoke, v(1).ring, v(5).ring, v(6).spoke, v(6).ring], [0, 0, 4, 1, 0]);
    t.eq(v(1).angle, 234);
    t.eq([v(40).x, v(40).y], [91, 0]);                       // 36-40 point at 3 o'clock, 40 outermost
    t.eq(near(v(63).x, 0) && near(v(63).y, -69), true);      // 61-65 straight up
    t.eq(near(v(13).x, 0) && v(13).y === 69, true);          // 11-15 straight down
    t.eq(g.labels.map(l => l.text), Array.from({ length: 20 }, (_, i) => String(5 * (i + 1))));
    const lab = (n) => g.labels.find(l => l.text === String(n));
    // "100 and 5 at about 7-8 o'clock, then 10/15 at the bottom, 25-45 up the right,
    //  50-65 at the top, 70-95 down the left"
    t.eq([7, 8].includes(Math.round(clock(lab(5)))) && [7, 8].includes(Math.round(clock(lab(100)))), true);
    t.eq(clock(lab(10)) > 6 && clock(lab(10)) < 7 && near(clock(lab(15)), 6), true);
    for (const n of [25, 30, 35, 40, 45]) t.eq(clock(lab(n)) > 1 && clock(lab(n)) < 5, true);
    for (const n of [50, 55, 60, 65]) t.eq(clock(lab(n)) > 10.5 || clock(lab(n)) < 2, true);
    for (const n of [70, 75, 80, 85, 90, 95]) t.eq(clock(lab(n)) > 7 && clock(lab(n)) < 11.5, true);
    t.eq(lab(40).x > 100 && near(lab(40).y, 0), true);       // outside the rim
    // a light line every 25 vials (after 25, 50, 75 and 100), from the hole to the rim
    t.eq(g.lines.length, 4);
    t.eq(g.lines.map(l => Math.round(clock({ x: l.x2, y: l.y2 }) * 2) / 2), [4.5, 1.5, 10.5, 7.5]);
    // the injector at vial 1's spoke, at the hole's edge
    t.eq(near(clock(g.injector), clock(v(1)), 0.01) && Math.hypot(g.injector.x, g.injector.y) < g.rIn, true);
    // no two vials touch, for the largest tray too
    for (const size of [100, 150, 12]) {
        const gg = T.geometry(size);
        let min = Infinity;
        for (let i = 0; i < gg.vials.length; i++) {
            for (let j = i + 1; j < gg.vials.length; j++) {
                min = Math.min(min, Math.hypot(gg.vials[i].x - gg.vials[j].x, gg.vials[i].y - gg.vials[j].y));
            }
        }
        t.eq(min > 2 * gg.vialR, true);
    }
    t.eq(T.geometry(12).labels.map(l => l.text), ['5', '10', '12']);

    // ── the turn: the current vial's spoke comes round to the injector, the short way ──
    t.eq([T.turnFor(1, 100), T.turnFor(5, 100), T.turnFor(6, 100), T.turnFor(40, 100), T.turnFor(100, 100)],
         [0, 0, 18, 126, 342]);
    t.eq([T.turnFor(null, 100), T.turnFor(101, 100)], [0, 0]);
    t.eq(T.nearestTurn(342, 0), 360);
    t.eq(T.nearestTurn(0, 342), -18);
    t.eq(T.nearestTurn(720, 18), 738);
    t.eq(T.nearestTurn(undefined, 90), 90);

    // ── the vial at the injector ──
    const run = (id, vial, state, extra) => Object.assign({ id, position: id, vial, name: '26-' + (1180 + id),
                                                            kind: 'sample', state }, extra || {});
    const seq = (state) => ({ id: 1, state });
    t.eq(T.currentVial({ sequence: seq('running'), runs: [run(1, 1, 'ended', { ended_at: 'x' }), run(2, 12, 'running')] }), 12);
    t.eq(T.currentVial({ sequence: seq('paused'), runs: [run(1, 1, 'ended', { started_at: 'x', ended_at: 'x' }),
                                                          run(2, 7, 'ended', { started_at: 'x', ended_at: 'x' }),
                                                          run(3, 8, 'waiting')] }), 7);
    t.eq(T.currentVial({ sequence: seq('draft'), runs: [run(1, 3, 'waiting')] }), null);
    t.eq(T.currentVial(null), null);

    // ── words: the QC sample is never named ──
    t.eq(T.runLabel({ kind: 'qc', name: 'AF26' }), 'QC sample');
    t.eq(T.runLabel({ kind: 'blank', name: 'Blank' }), 'Blank');
    t.eq(T.runLabel({ kind: 'cal', name: 'CAL' }), 'CAL standard');
    t.eq(T.runLabel({ kind: 'sample', name: '26-1187' }), '26-1187');
    const now = Date.parse('2026-12-07T20:00:00');
    const view = {
        sequence: seq('running'),
        runs: [run(1, 2, 'ended', { kind: 'qc', name: 'AF26', started_at: '2026-12-07T19:00:00', ended_at: '2026-12-07T19:30:00', sample_id: 501 }),
               run(2, 12, 'running', { started_at: '2026-12-07T19:40:00', sample_id: 502 }),
               run(3, 13, 'waiting')],
    };
    const det = T.vialRuns(view, { nowMs: now, cycleMin: 30 });
    t.eq(det.get(2).label, 'QC sample');
    t.eq(det.get(2).sampleId, 501);
    t.eq(det.get(2).timeText, 'ended 7:30 pm');
    t.eq(det.get(12).timeText, 'since 7:40 pm');
    t.eq(det.get(13).timeText, 'starts about 8:10 pm');
    t.eq(det.get(13).sampleId, null);
    t.eq(T.vialText({ vial: 12, state: 'running' }, det.get(12)), 'Vial 12: 26-1182, injecting now, since 7:40 pm');
    t.eq(T.vialText({ vial: 2, state: 'done' }, det.get(2)), 'Vial 2: QC sample, done, ended 7:30 pm');
    t.eq(T.vialText({ vial: 40, state: 'empty' }, null), 'Vial 40: empty');
    t.eq([...det].map(([n, d]) => T.vialText({ vial: n, state: 'done' }, d)).join(' ').includes('AF26'), false);

    // ── the tracker line ──
    t.eq(T.tracker({ kind: null, view: null }, now).text, 'No sequence');
    const draft = { kind: 'draft', view: { sequence: seq('draft'), runs: Array.from({ length: 30 }, (_, i) => run(i + 1, i + 1, 'waiting')) } };
    t.eq(T.tracker(draft, now).text, 'Idle · 30 vials loaded');
    const runs31 = Array.from({ length: 31 }, (_, i) => run(i + 1, i + 4, i < 8 ? 'ended' : (i === 8 ? 'running' : 'waiting')));
    const live = { kind: 'active', view: { sequence: seq('running'), runs: runs31,
                                           eta: { finish_at: '2026-12-07T21:40:00', on_hold: false }, gate: { reason: 'run-in-progress' } } };
    t.eq(T.tracker(live, now).text, 'Vial 12 running · 8 done · 22 left · ends about 9:40 pm');
    t.eq(T.tracker(live, now).tone, 'run');
    const between = { kind: 'active', view: Object.assign({}, live.view, {
        runs: runs31.map(r => (r.state === 'running' ? Object.assign({}, r, { state: 'waiting' }) : r)),
        gate: { reason: 'waiting-qc' } }) };
    t.eq(T.tracker(between, now).text, 'Waiting for the QC result · 8 done · 23 left · ends about 9:40 pm');
    const paused = { kind: 'active', view: Object.assign({}, between.view, { sequence: seq('paused') }) };
    t.eq(T.tracker(paused, now).text, 'Paused · 8 done · 23 left');
    t.eq(T.tracker(Object.assign({ qcOnly: true }, between, { view: Object.assign({}, between.view, { gate: { reason: 'qc-only' } }) }), now).text,
         'QC only · samples wait · 8 done · 23 left');
    const starting = { kind: 'active', view: { sequence: seq('starting'), runs: runs31.slice(8).map(r => Object.assign({}, r, { state: 'waiting' })) } };
    t.eq(T.tracker(starting, now).text, 'Starting · 23 vials loaded');
    const tomorrow = { kind: 'active', view: Object.assign({}, live.view, { eta: { finish_at: '2026-12-08T01:10:00' } }) };
    t.eq(T.tracker(tomorrow, now).text.endsWith('ends about tomorrow 1:10 am'), true);
    t.eq(T.tracker({ kind: 'draft', view: { sequence: seq('draft'), runs: [run(1, 3, 'waiting')] } }, now).text, 'Idle · 1 vial loaded');

    // ── a tray answer ──
    const tr = T.fromTray({ instrument_id: 'gc2', kind: 'active', qc_only: true, rack: { tray_size: 50 },
                            view: { sequence: { id: 3, state: 'running' }, runs: [], rack: { tray_size: 50, qc_vial: 2 } } }, now);
    t.eq([tr.kind, tr.rack.tray_size, tr.rack.blank_vial, tr.qcOnly, tr.instrumentId], ['active', 50, 1, true, 'gc2']);
    t.eq(T.fromTray({ kind: 'nope', view: null }, now).kind, null);
    t.eq(T.fromTray(null, now).rack.tray_size, 100);

    // ── keyboard and taps ──
    t.eq([T.stepVial(12, 'ArrowRight', 100), T.stepVial(100, 'ArrowRight', 100), T.stepVial(1, 'ArrowLeft', 100),
          T.stepVial(12, 'PageDown', 100), T.stepVial(3, 'PageUp', 100), T.stepVial(50, 'Home', 100),
          T.stepVial(5, 'End', 100), T.stepVial(5, 'x', 100)], [13, 1, 100, 17, 98, 1, 100, null]);
    t.eq(T.nearestVial(g, v(37).x + 1, v(37).y - 1), 37);
    t.eq(T.nearestVial(g, 0, 0), null);
    t.eq(T.nearestVial(g, 200, 0), null);

    // ── ChemStation's live stage and its timer (the adapter, with a fake status) ──
    const READ = Date.parse('2026-12-07T20:00:00');
    // v9.5.2's fields (placeholders until their names land: STAGE_FIELDS)
    t.eq(T.STAGE_FIELDS.stage, 'stage');
    const fake = { live: true, age_s: 2, state: 'RUN', time_in_state_s: 400,
                   block: { stage: 'run', run_time_min: 6.3, expected_min: 11.6, vial: 1 } };
    const stg = T.liveStage(fake, READ, { vial: 1, label: 'Blank' });
    t.eq([stg.words, stg.elapsedS, stg.expectedS, stg.vial], ['Data capture', 378, 696, 1]);
    t.eq(T.stageView(stg, READ).text, 'Data capture · 6:18 of about 11:36 · vial 1 (Blank)');
    t.eq(T.stageView(stg, READ).fraction.toFixed(3), (378 / 696).toFixed(3));
    // the timer ticks in the browser from the reading
    t.eq(T.stageView(stg, READ + 42000).timer, '7:00');
    // an old reading says how old (past STALE_S: two heartbeats missed)
    t.eq(T.stageView(stg, READ + 49000).stale, true);
    t.eq(T.stageView(stg, READ + 49000).text.endsWith(' · as of 51 s ago'), true);
    t.eq(T.stageView(stg, READ + 9000).stale, false);
    // the same fields at the status's top level win
    t.eq(T.liveStage({ live: true, stage: 'not-ready', run_time_min: 2 + 10 / 60 }, READ).words, 'Waiting for the GC to be ready');
    t.eq(T.stageView(T.liveStage({ live: true, stage: 'not-ready', run_time_min: 2 + 10 / 60 }, READ), READ).text,
         'Waiting for the GC to be ready · 2:10');
    t.eq(T.stageView(T.liveStage({ live: true, stage: 'post-run' }, READ, { vial: 4, label: '26-1184' }), READ).text,
         'Post-run (processing the run) · vial 4 (26-1184)');
    // before v9.5.2: ChemStation's own state, timed from when it began; no "of about"
    const old = T.liveStage({ live: true, age_s: 1, state: 'RUN', time_in_state_s: 125, block: { acq_status: 'RUN' } }, READ,
                            { vial: 9, label: '26-1189' });
    t.eq(T.stageView(old, READ).text, 'Data capture · 2:05 · vial 9 (26-1189)');
    t.eq(T.stageView(old, READ).fraction, null);
    t.eq(T.stageView(T.liveStage({ live: true, state: 'PRERUN', time_in_state_s: 5 }, READ), READ).text, 'Ready');
    // the QC sample stays unnamed (the label is the tray's own words)
    t.eq(T.stageView(T.liveStage({ live: true, state: 'RUN', time_in_state_s: 60 }, READ, { vial: 2, label: T.runLabel({ kind: 'qc', name: 'AF26' }) }), READ).text,
         'Data capture · 1:00 · vial 2 (QC sample)');
    // nothing to say: no status, an agent not live, a state with no words
    t.eq([T.liveStage(null, READ), T.liveStage({ live: false, state: 'RUN' }, READ), T.liveStage({ live: true, state: 'STANDBY' }, READ)],
         [null, null, null]);
    t.eq(T.stageView(null, READ), null);
    t.eq([T.clockSecs(0), T.clockSecs(59.9), T.clockSecs(378), T.clockSecs(3725)], ['0:00', '0:59', '6:18', '1:02:05']);
    // a tray answer carries the hub's ChemStation status
    t.eq(T.fromTray({ kind: null, chemstation: { state: 'RUN' } }, READ).chemstation, { state: 'RUN' });

    // ── review fixes ──
    // the status comes with the 30 s heartbeat: 25 s old is fresh, not "as of"; past a
    // minute (two heartbeats missed) it says how old
    const hb = T.liveStage({ live: true, age_s: 20, state: 'RUN', time_in_state_s: 100 }, READ, { vial: 3, label: '26-1183' });
    t.eq(T.stageView(hb, READ + 5000).stale, false);
    t.eq(T.stageView(hb, READ + 5000).text, 'Data capture · 1:45 · vial 3 (26-1183)');
    t.eq(T.stageView(hb, READ + 45000).stale, true);
    t.eq(T.stageView(hb, READ + 45000).text.endsWith(' · as of 65 s ago'), true);
    t.eq(T.STALE_S >= 45 && T.STALE_S <= 60, true);

    // every two vial states differ by more than hue: fill, ring, mark or size
    const states = Object.keys(T.STATE_CUES);
    for (const s of ['empty', 'waiting', 'running', 'done', 'before-fail', 'qc-fail', 'qc-only-wait', 'problem',
                     'loaded', 'clash', 'blank', 'qc', 'cal']) t.eq(states.includes(s), true);
    const shape = (c) => [c.fill, c.ring, c.mark, c.size].join('/');
    // the builder's loaded/blank/qc/cal are the Run page's waiting (with the kind's ring); clash is problem
    const SAME = [['waiting', 'loaded'], ['problem', 'clash']];
    for (let i = 0; i < states.length; i++) {
        for (let j = i + 1; j < states.length; j++) {
            const a = states[i], b = states[j];
            if (SAME.some(p => p.includes(a) && p.includes(b))) continue;
            if (['blank', 'qc', 'cal'].includes(a) || ['blank', 'qc', 'cal'].includes(b)) continue;   // a kind, not a state
            t.eq(shape(T.STATE_CUES[a]) !== shape(T.STATE_CUES[b]), true);
        }
    }
    t.eq(T.STATE_CUES.done.mark, 'check');
    t.eq(T.STATE_CUES['qc-fail'].mark, 'cross');
    t.eq(T.STATE_CUES.waiting.mark, 'none');
};
