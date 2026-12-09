// v10.2 (Ryan: "it says paused but a local sequence is running, so add it in there too"):
// wording everywhere the hub's state shows when ChemStation runs a sequence started at the GC
// (paused, idle / no hub sequence, draft, QC only, held), with vial/stage/timer/data file when
// known and v10.1.1's one-clock freshness rule (stale status never reads as current).
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
const U = require('../../static/js/ui_logic.js');
global.GCUi = U;
const RS = require('../../static/js/run_setup_logic.js');
global.GCRunSetupLogic = RS;
const RV = require('../../static/js/run_view.js');
global.GCRunView = RV;
const T = require('../../static/js/tray_logic.js');

const pad = (n) => String(n).padStart(2, '0');
const wall = (ms) => {
    const d = new Date(ms);
    return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) +
        ' ' + pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds());
};

module.exports = (t) => {
    const NOW = 1000000;
    const GC = Date.UTC(2026, 11, 8, 9, 44, 18);
    const pcBlock = (over, skewS) => Object.assign({
        bridge: 'ok', service: 'log', acq_status: 'RUN', sequence_on: 1,
        stage: 'Data capture', run_time_min: 6.3,
        run_time_at: wall(GC + (skewS || 0) * 1000), polled_at: wall(GC + (skewS || 0) * 1000),
        expected_run_min: 11.6, vial: 39, seq_line: 1,
        pc_run: 'sequence', pc_data_file: null,
    }, over || {});
    const mkCs = (overBlock, overCs, skewS) => RV.fromChemstation(Object.assign({
        block: pcBlock(overBlock, skewS), age_s: 10, live: true, run_status_age_s: 10,
    }, overCs || {}), NOW);

    // ── freshness & hasPcSequence / pcSequenceText / pcSequenceWords ──────
    const fresh = mkCs();
    t.eq(RV.hasPcSequence(fresh, NOW), true);
    t.eq(RV.pcSequenceText(fresh, NOW),
         'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39');
    t.eq(RV.pcSequenceWords(fresh),
         'ChemStation is running a sequence started at the GC · Data capture · vial 39');

    // skew invariance: GC clock off by minutes or an hour reads the same
    for (const skew of [-90, 90, 3600]) {
        t.eq(RV.pcSequenceText(mkCs(null, null, skew), NOW), RV.pcSequenceText(fresh, NOW));
    }

    // once ChemStation's log names the run's own data file, it is shown
    const withFile = mkCs({ pc_data_file: 'GC2_R000099' });
    t.eq(RV.pcSequenceText(withFile, NOW),
         'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39 (GC2_R000099)');
    t.eq(RV.pcSequenceWords(withFile),
         'ChemStation is running a sequence started at the GC · Data capture · vial 39 (GC2_R000099)');

    // data file without vial, and no stage yet
    t.eq(RV.pcSequenceText(mkCs({ vial: null, pc_data_file: 'GC2_R000099' }), NOW),
         'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · GC2_R000099');
    t.eq(RV.pcSequenceText(mkCs({ stage: null, run_time_min: null, expected_run_min: null }), NOW),
         'ChemStation is running a sequence started at the GC · vial 39');
    t.eq(RV.pcSequenceText(mkCs({ stage: null, run_time_min: null, expected_run_min: null, vial: null }), NOW),
         'ChemStation is running a sequence started at the GC');

    // stale: hub says live=false, or browser waited past 90 s, or older agent (no pc_run)
    t.eq(RV.hasPcSequence(mkCs(null, { live: false, age_s: 120 }), NOW), false);
    t.eq(RV.pcSequenceText(mkCs(null, { live: false, age_s: 120 }), NOW), null);
    t.eq(RV.hasPcSequence(fresh, NOW + 85000), false);   // age 10 + 85 = 95 > 90 s
    t.eq(RV.pcSequenceText(fresh, NOW + 85000), null);
    const older = RV.fromChemstation({ block: { bridge: 'ok', service: 'log', acq_status: 'RUN', sequence_on: 1 }, age_s: 5, live: true }, NOW);
    t.eq(RV.hasPcSequence(older, NOW), false);
    // live but status read 60 s ago: shows "as of" and freezes the timer at the reading's value
    t.eq(RV.pcSequenceText(mkCs(null, { run_status_age_s: 60 }), NOW),
         'ChemStation is running a sequence started at the GC · Data capture · 6:18 of about 11:36 · vial 39 · as of 1 min ago');

    // ── Run page statePill ────────────────────────────────────────────────
    const pausedView = {
        sequence: { id: 7, state: 'paused', paused_by: 'ChemStation', paused_at: '2026-12-08T16:42:00Z', pause_reason: 'refused' },
        runs: [{ id: 1, position: 1, vial: 1, kind: 'blank', name: 'Blank', state: 'ended' },
               { id: 2, position: 2, vial: 39, kind: 'sample', name: '26-9999', state: 'waiting' }],
        gate: { decision: 'hold', reason: 'paused' },
    };
    t.eq(RV.statePill(pausedView, { pcSequence: true }), { text: 'Paused · sequence running at GC', tone: 'held' });
    t.eq(RV.statePill(pausedView), { text: 'Paused', tone: 'held' });
    t.eq(RV.statePill(null, { pcSequence: true }), { text: 'No hub sequence · sequence running at GC', tone: 'run' });
    t.eq(RV.statePill({ sequence: { id: 1, state: 'draft' }, runs: [] }, { pcSequence: true }),
         { text: 'No hub sequence · sequence running at GC', tone: 'run' });
    const qcView = {
        sequence: { id: 8, state: 'running' },
        runs: [{ id: 1, position: 1, vial: 12, kind: 'sample', name: '26-1001', state: 'waiting' }],
        gate: { decision: 'hold', reason: 'qc-only' },
    };
    t.eq(RV.statePill(qcView, { qcOnly: true, pcSequence: true }),
         { text: 'Held before vial 12 · 1 waiting · sequence running at GC', tone: 'held' });
    const heldView = {
        sequence: { id: 9, state: 'running' },
        runs: [{ id: 1, position: 1, vial: 12, kind: 'sample', name: '26-1001', state: 'refused' }],
        gate: { decision: 'hold', reason: 'needs-a-person', run_id: 1 },
    };
    t.eq(RV.statePill(heldView, { pcSequence: true }),
         { text: 'Held · needs a person · sequence running at GC', tone: 'held' });

    // ── Run page gateSentence ─────────────────────────────────────────────
    const pausedGate = RV.gateSentence({ decision: 'hold', reason: 'paused' },
        { gcName: 'GC-2', runs: pausedView.runs, sequence: pausedView.sequence, nowMs: NOW, pcSequence: true });
    t.eq(pausedGate.action, 'resume');
    t.eq(pausedGate.tone, 'warn');
    t.eq(pausedGate.text.includes('Paused by ChemStation') &&
         pausedGate.text.includes('ChemStation is running a sequence started at the GC'), true);
    const qcGate = RV.gateSentence({ decision: 'hold', reason: 'qc-only' },
        { gcName: 'GC-2', runs: qcView.runs, sequence: qcView.sequence, nowMs: NOW, pcSequence: true });
    t.eq(qcGate.text, 'Customer samples wait: GC-2 is QC only. ChemStation is running a sequence started at the GC.');

    // ── Run page idle card (logStateText / gcStateText): never uses hub vial name ──
    const hubNamer = () => 'HUB_SAMPLE_NEVER_USE';
    t.eq(RV.gcStateText(fresh, NOW, null, null, hubNamer),
         { text: 'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39', tone: 'final' });
    t.eq(RV.gcStateText(mkCs(null, { live: false, age_s: 120 }), NOW, null, null, hubNamer).tone, 'error');
    t.eq(RV.gcStateText(mkCs(null, { live: false, age_s: 120 }), NOW, null, null, hubNamer).text.includes('started at the GC'), false);

    // ── Instruments card run line (cardText) ──────────────────────────────
    const rsLive = {
        stage: 'Data capture', run_time_min: 6.3, run_time_at: wall(GC), polled_at: wall(GC),
        expected_run_min: 11.6, vial: 39, seq_line: 1, age_s: 10, read_at: NOW,
    };
    const pausedSummary = { sequence_id: 7, gate_reason: 'paused', qc_only: false, service: 'log',
                            sequence_on: 1, pc_run: 'sequence', pc_data_file: null, run_status: rsLive };
    t.eq(RV.cardText(pausedSummary, NOW, { trayShows: true, agentLive: true }),
         'held · paused · sequence running at GC');
    // stale agent: never claims PC sequence is running
    t.eq(RV.cardText(pausedSummary, NOW, { trayShows: true, agentLive: false }),
         'held · paused');
    // without trayShows: says both paused and the full PC sequence stage/timer/vial
    t.eq(RV.cardText(pausedSummary, NOW, { agentLive: true }),
         'held · paused · ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39');
    // QC only + PC sequence
    const qcSummary = { sequence_id: 8, gate_reason: 'qc-only', qc_only: true, service: 'log',
                        sequence_on: 1, pc_run: 'sequence', pc_data_file: null, run_status: rsLive };
    t.eq(RV.cardText(qcSummary, NOW, { trayShows: true, agentLive: true }),
         'QC only · samples wait · sequence running at GC');
    // No hub sequence + PC sequence
    const idleSummary = { sequence_id: null, gate_reason: null, qc_only: false, service: 'log',
                          state: 'RUN', sequence_on: 1, pc_run: 'sequence', pc_data_file: null, run_status: rsLive };
    t.eq(RV.cardText(idleSummary, NOW, { trayShows: true, agentLive: true }),
         'no hub sequence · sequence running at GC');
    t.eq(RV.cardText(idleSummary, NOW, { agentLive: true }),
         'no hub sequence · ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39');

    // ── Tray tracker line & cardStage (Instruments cards + GC page) ───────
    t.eq(T.tracker({ kind: 'active', view: pausedView, qcOnly: false }, NOW, { pcSequence: true }),
         { text: 'Paused · 1 done · 1 left · sequence running at GC', tone: 'held' });
    t.eq(T.tracker({ kind: null, view: null, qcOnly: false }, NOW, { pcSequence: true }),
         { text: 'No hub sequence · sequence running at GC', tone: 'run' });
    t.eq(T.tracker({ kind: 'draft', view: { sequence: { state: 'draft' }, runs: pausedView.runs }, qcOnly: false }, NOW, { pcSequence: true }),
         { text: 'Idle · 2 vials loaded · sequence running at GC', tone: 'run' });
    t.eq(T.tracker({ kind: 'active', view: qcView, qcOnly: true }, NOW, { pcSequence: true }),
         { text: 'QC only · samples wait · 0 done · 1 left · sequence running at GC', tone: 'held' });

    // cardStage with PC sequence: shows stage/timer/vial, progress bar, never hub vial name, never marks hub vial running
    const stg = T.cardStage({ summary: pausedSummary, agentLive: true, name: 'GC-2',
                              summarySeenAt: NOW, nowMs: NOW, view: pausedView, current: 39 });
    t.eq(stg.text, 'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39');
    t.eq(stg.fraction.toFixed(3), (388 / 696).toFixed(3));
    t.eq(stg.onVial, null);

    // cardStage with PC sequence + data file
    const stgFile = T.cardStage({ summary: Object.assign({}, pausedSummary, { pc_data_file: 'GC2_R000099' }),
                                  agentLive: true, name: 'GC-2', summarySeenAt: NOW, nowMs: NOW, view: pausedView, current: 39 });
    t.eq(stgFile.text, 'ChemStation is running a sequence started at the GC · Data capture · 6:28 of about 11:36 · vial 39 (GC2_R000099)');

    // cardStage with PC sequence before run_status has a stage
    const stgEarly = T.cardStage({ summary: { sequence_id: 7, pc_run: 'sequence', pc_data_file: null, run_status: null },
                                   agentLive: true, name: 'GC-2', summarySeenAt: NOW, nowMs: NOW, view: pausedView, current: null });
    t.eq(stgEarly, { text: 'ChemStation is running a sequence started at the GC', fraction: null, onVial: null });

    // cardStage when agent stopped reporting: stale PC sequence never shown
    t.eq(T.cardStage({ summary: pausedSummary, agentLive: false, name: 'GC-2',
                       summarySeenAt: NOW, nowMs: NOW, view: pausedView, current: 39 }),
         { text: "GC-2's computer isn't reporting.", fraction: null, onVial: null });
};
