// v10.3.2: reading and showing an already-running ChemStation run (single run,
// PC sequence, or live ChemStation run while a hub sequence is paused/failed).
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
    const NOW = 2000000;
    const GC = Date.UTC(2026, 11, 8, 22, 0, 0);
    const mkCs = (overBlock, overCs) => RV.fromChemstation(Object.assign({
        block: Object.assign({
            bridge: 'ok', service: 'log', acq_status: 'RUN', sequence_on: 0,
            stage: 'Data capture', run_time_min: 4.0,
            run_time_at: wall(GC), polled_at: wall(GC),
            expected_run_min: 12.0, vial: 14, seq_line: null,
            pc_run: 'run', pc_data_file: '26-5555',
        }, overBlock || {}),
        age_s: 5, live: true, run_status_age_s: 5,
    }, overCs || {}), NOW);

    // 1. Single run started at the GC
    const single = mkCs();
    t.eq(RV.pcRunKind(single, NOW), 'run');
    t.eq(RV.hasPcSequence(single, NOW), false);
    const active = RV.activeChemstationRun(single, NOW);
    t.eq(active, { kind: 'run', pc: 'run', vial: 14, stage: 'Data capture', dataFile: '26-5555', method: null });
    t.eq(RV.pcRunText(single, NOW),
         'ChemStation is running a run started at the GC · Data capture · 4:05 of about 12:00 · vial 14 (26-5555)');
    t.eq(RV.pcRunWords(single),
         'ChemStation is running a run started at the GC · Data capture · vial 14 (26-5555)');
    t.eq(RV.gcStateText(single, NOW).text,
         'ChemStation is running a run started at the GC · Data capture · 4:05 of about 12:00 · vial 14 (26-5555)');
    t.eq(RV.runningPill([], single, NOW), 'GC running · vial 14 · Data capture');
    t.eq(RV.statePill(null, { pcRun: 'run' }), { text: 'No hub sequence · run running at GC', tone: 'run' });

    // 2. Active ChemStation run even when pc_run is null (e.g. late start / after hub timeout)
    const lateStart = mkCs({ sequence_on: 1, pc_run: null, pc_data_file: null, data_file: 'GC1_R000010.D', vial: 7 });
    t.eq(RV.pcRunKind(lateStart, NOW), null);
    t.eq(RV.activeChemstationRun(lateStart, NOW), {
        kind: 'sequence', pc: null, vial: 7, stage: 'Data capture', dataFile: 'GC1_R000010', method: null,
    });
    t.eq(RV.runningPill([], lateStart, NOW), 'GC running · vial 7 · Data capture');
    t.eq(RV.statePill({ sequence: { id: 3, state: 'paused' }, runs: [] }, { csRunning: true }),
         { text: 'Paused · ChemStation running', tone: 'held' });
    t.eq(RV.statePill(null, { csRunning: true }),
         { text: 'No hub sequence · ChemStation running', tone: 'run' });

    // 3. Stale/offline agent never claims an active run
    const stale = mkCs(null, { live: false, age_s: 120 });
    t.eq(RV.activeChemstationRun(stale, NOW), null);
    t.eq(RV.runningPill([], stale, NOW), null);
    t.eq(RV.activeChemstationRun(single, NOW + 90000), null);

    // 4. chemstationAlert warns instead of offering Retry when ChemStation is already running
    const failedView = {
        sequence: { id: 12, state: 'paused', pause_reason: 'failed' },
        runs: [{ id: 50, position: 1, vial: 7, name: '26-1001', kind: 'sample',
                 state: 'failed', state_detail: 'ChemStation did not start the sequence within 120 s', resolution: null }],
        gate: { decision: 'hold', reason: 'needs-a-person', run_id: 50 },
    };
    const alert = RV.chemstationAlert(failedView, {
        gcName: 'GC-1', csRunning: true, csRunText: 'Data capture · 4:05 of about 12:00 · vial 7',
    });
    t.eq(alert.kind, 'already-running');
    t.eq(alert.canRetry, false);
    t.eq(alert.title, 'ChemStation is already running on GC-1');
    t.eq(alert.summary.includes('actively in progress'), true);
    t.eq(alert.summary.includes('vial 7'), true);

    // 5. Instruments card & tray tracker handle single runs and active runs over old refusals
    t.eq(T.tracker({ kind: null, view: null, qcOnly: false }, NOW, { pcRun: 'run' }),
         { text: 'No hub sequence · run running at GC', tone: 'run' });
    t.eq(T.tracker({ kind: 'active', view: failedView, qcOnly: false }, NOW, { csRunning: true }),
         { text: 'Paused · 0 done · 1 left · ChemStation running', tone: 'held' });
    const rsLive = {
        stage: 'Data capture', run_time_min: 4.0, run_time_at: wall(GC), polled_at: wall(GC),
        expected_run_min: 12.0, vial: 14, seq_line: null, age_s: 5, read_at: NOW,
    };
    const summaryWithRefusal = {
        sequence_id: 12, gate_reason: 'paused', state: 'RUN', sequence_on: 1,
        pc_run: null, pc_data_file: null,
        start_stage: { n: 0, text: 'Refused: old error', since_s: 0 },
        run_status: rsLive,
    };
    const csStage = T.cardStage({
        summary: summaryWithRefusal, agentLive: true, name: 'GC-1',
        summarySeenAt: NOW, nowMs: NOW, view: failedView, current: null,
    });
    t.eq(csStage.text.startsWith('Data capture · 4:05 of about 12:00 · vial 14'), true);

    const singleCard = RV.cardText({
        sequence_id: null, state: 'RUN', sequence_on: 0, pc_run: 'run', pc_data_file: '26-5555',
        run_status: rsLive,
    }, NOW, { trayShows: true, agentLive: true });
    t.eq(singleCard, 'no hub sequence · run running at GC');

    // 6. ChemStation-initiated sequence: timeline blocks, layout, and tray overlay
    const seqCs = mkCs({
        sequence_on: 1, pc_run: 'sequence', pc_data_file: null, vial: 14, method: 'SIMDISTB.M',
        seq_runs: [
            { line: 1, vial: 1, started_at: wall(GC - 30 * 60000), ended_at: wall(GC - 18 * 60000), data_file: 'BLANK1', state: 'ended' },
            { line: 2, vial: 8, started_at: wall(GC - 16 * 60000), ended_at: wall(GC - 15 * 60000), data_file: null, state: 'failed' },
            { line: 3, vial: 14, started_at: wall(GC - 4 * 60000), ended_at: null, data_file: null, state: 'running' },
        ],
    });
    const blocks = RV.csTimelineBlocks(seqCs, NOW);
    t.eq(blocks.length, 3);
    t.eq(blocks[0].state, 'done');
    t.eq(blocks[0].text, 'BLANK1');
    t.eq(blocks[1].state, 'problem');
    t.eq(blocks[1].text, 'Vial 8');
    t.eq(blocks[2].state, 'running');
    t.eq(blocks[2].vial, 14);
    const lay = RV.timelineLayout(blocks, { nowMs: NOW, cycleMin: 12, pxPerMin: 7.4, minPx: 136, gapPx: 6 });
    t.eq(lay.width > 400, true);
    t.eq(lay.now !== null, true);
    t.eq(RV.csTimelineCaption(blocks, seqCs, NOW).includes('vial 14 running'), true);
    t.eq(RV.csTimelineCaption(blocks, seqCs, NOW).includes('1 done'), true);

    // Tray overlay with NO hub sequence: colors done/problem/running vials, turns to vial 14, ticks timer
    const ov = T.overlayChemstationTray([], null, {
        rack: { tray_size: 20 }, cs: seqCs, agentLive: true, nowMs: NOW, hubInFlight: false,
    });
    t.eq(ov.active, true);
    t.eq(ov.current, 14);
    t.eq(ov.cells.find(c => c.vial === 1).state, 'done');
    t.eq(ov.cells.find(c => c.vial === 8).state, 'problem');
    t.eq(ov.cells.find(c => c.vial === 14).state, 'running');
    t.eq(ov.stage.timer, '4:05');
    t.eq(ov.stage.fraction > 0.3 && ov.stage.fraction < 0.4, true);

    // Tray overlay from /api/live summary (Instruments card / GC page)
    const ovSummary = T.overlayChemstationTray([], null, {
        rack: { tray_size: 20 },
        summary: {
            service: 'log', state: 'RUN', sequence_on: 1, pc_run: 'sequence', pc_data_file: null,
            run_status: Object.assign({}, rsLive, { seq_runs: seqCs.block.seq_runs }),
        },
        summarySeenAt: NOW, agentLive: true, nowMs: NOW, hubInFlight: false,
    });
    t.eq(ovSummary.active, true);
    t.eq(ovSummary.current, 14);
    t.eq(ovSummary.cells.find(c => c.vial === 1).state, 'done');
    t.eq(ovSummary.cells.find(c => c.vial === 14).state, 'running');
    t.eq(ovSummary.stage.timer, '4:05');

    // Never overrides an active hub run in flight
    const ovHub = T.overlayChemstationTray([], 3, {
        rack: { tray_size: 20 }, cs: seqCs, agentLive: true, nowMs: NOW, hubInFlight: true,
    });
    t.eq(ovHub.active, false);
    t.eq(ovHub.current, 3);

    // 7. v10.4.0: Passive .S seq_table populates past, running, AND upcoming waiting vials with real names + ETA
    const tableCs = mkCs({
        sequence_on: 1, pc_run: 'sequence', pc_data_file: null, vial: 46, method: 'SIMDISTB.M',
        expected_run_min: 12.0,
        seq_runs: [
            { line: 45, vial: 45, started_at: wall(GC - 16 * 60000), ended_at: wall(GC - 4 * 60000), data_file: 'GC2_R000168', state: 'ended' },
            { line: 46, vial: 46, started_at: wall(GC - 4 * 60000), ended_at: null, data_file: 'GC2_R000169', state: 'running' },
        ],
        seq_table: {
            name: 'DEF_GC1', current_line: 46, total: 4, curr_data_file: 'GC2_R000169',
            rows: [
                { line: 1, vial: 1, name: '[B] Blank', data_file: 'GC2_R000125', inj: 1, sample_type: 1, state: 'ended' },
                { line: 45, vial: 45, name: '26-1197', data_file: 'GC2_R000168', inj: 1, sample_type: 1, state: 'ended' },
                { line: 46, vial: 46, name: '26-1198', data_file: 'GC2_R000169', inj: 1, sample_type: 1, state: 'running' },
                { line: 47, vial: 47, name: '26-1199', data_file: 'GC2_R000170', inj: 1, sample_type: 1, state: 'waiting' },
            ],
        },
    });
    const obsTable = RV.csObservedRuns(tableCs, NOW);
    t.eq(obsTable.length, 4);
    t.eq(obsTable[0].state, 'ended');
    t.eq(obsTable[0].name, '[B] Blank');
    t.eq(obsTable[0].kind, 'blank');
    t.eq(obsTable[1].kind, 'sample');
    t.eq(obsTable[0].startMs < obsTable[1].startMs, true);
    t.eq(obsTable[2].state, 'running');
    t.eq(obsTable[2].name, '26-1198');
    t.eq(obsTable[3].state, 'waiting');
    t.eq(obsTable[3].name, '26-1199');
    t.eq(obsTable[3].startMs > NOW, true);

    const tBlocks = RV.csTimelineBlocks(tableCs, NOW);
    t.eq(tBlocks.map(b => b.state), ['done', 'done', 'running', 'waiting']);
    t.eq(tBlocks[0].text, 'Blank');
    t.eq(tBlocks[2].text, '26-1198');
    t.eq(tBlocks[3].text, '26-1199');

    const tEta = RV.csTimelineEta(tableCs, NOW, 12);
    t.eq(tEta.done, 2);
    t.eq(tEta.running, 1);
    t.eq(tEta.left, 1);
    t.eq(tEta.total, 4);
    t.eq(tEta.hasTable, true);
    t.eq(tEta.finishAtMs > NOW + 15 * 60000, true);
    const tCap = RV.csTimelineCaption(tBlocks, tableCs, NOW, 12);
    t.eq(tCap.includes('3 of 4 runs'), true);
    t.eq(tCap.includes('last run ends ~'), true);

    const ovTable = T.overlayChemstationTray([], null, {
        rack: { tray_size: 50 }, cs: tableCs, agentLive: true, nowMs: NOW, hubInFlight: false,
    });
    t.eq(ovTable.cells.find(c => c.vial === 1).state, 'done');
    t.eq(ovTable.cells.find(c => c.vial === 1).kind, 'blank');
    t.eq(ovTable.cells.find(c => c.vial === 46).state, 'running');
    t.eq(ovTable.cells.find(c => c.vial === 46).lines[0], '26-1198');
    t.eq(ovTable.cells.find(c => c.vial === 47).state, 'waiting');
    t.eq(ovTable.cells.find(c => c.vial === 47).lines[0], '26-1199');

    // 8. v10.4.0: ALS abort-wait / sample-overlap warning
    const okAls = mkCs({
        als_info: { method: 'SIMDISTB.M', post_washes_a: 2, post_washes_b: 2, sample_overlap: false, recommended_abort_wait_s: 45 },
    });
    t.eq(RV.alsWarning(okAls, { abort_wait_s: 60 }), null);

    const shortAls = mkCs({
        als_info: { method: 'SIMDISTB.M', post_washes_a: 5, post_washes_b: 5, sample_overlap: false, recommended_abort_wait_s: 75 },
    });
    const wShort = RV.alsWarning(shortAls, { abort_wait_s: 60 });
    t.eq(wShort.shortWait, true);
    t.eq(wShort.sampleOverlap, false);
    t.eq(wShort.text.includes('10 post-injection washes'), true);
    t.eq(wShort.text.includes('75 s'), true);

    const overlapAls = mkCs({
        als_info: { method: 'SIMDISTB.M', post_washes_a: 2, post_washes_b: 2, sample_overlap: true, recommended_abort_wait_s: 45 },
    });
    const wOverlap = RV.alsWarning(overlapAls, { abort_wait_s: 60 });
    t.eq(wOverlap.sampleOverlap, true);
    t.eq(wOverlap.shortWait, false);
    t.eq(wOverlap.text.includes('Sample Overlap'), true);

    // 9. v10.4.1: Center progress circle closes 0->1 across every portion of the run using method_timings
    const MT = { run_min: 11.6, postrun_min: 2.0, equil_min: 0.5, notready_min: 3.5, inject_min: 1.0 };
    t.eq([T.stagePhase('Data capture'), T.stagePhase('Post-run (processing the run)'),
          T.stagePhase('Injecting'), T.stagePhase('Getting ready (GC not ready yet)'), T.stagePhase('Ready')],
         ['capture', 'postrun', 'injecting', 'notready', null]);

    // Data capture uses method_timings.run_min (even before rolling median expected_run_min exists)
    const capCs = mkCs({
        stage: 'Data capture', run_time_min: 5.8, expected_run_min: null, method_timings: MT,
        run_time_at: wall(GC), polled_at: wall(GC),
    }, { age_s: 0, run_status_age_s: 0 });
    const pCap = T.runProgress(capCs, NOW);
    t.eq(pCap.timer, '5:48');
    t.eq(pCap.fraction.toFixed(2), '0.50');

    // Post-run resets to 0->1 against postrun_min (2.0 min), and runStatusText shows "of about 2:00"
    const postCs = mkCs({
        acq_status: 'POSTRUN', stage: 'Post-run (processing the run)',
        run_time_min: 1.0, expected_run_min: 11.6, method_timings: MT,
        run_time_at: wall(GC), polled_at: wall(GC),
    }, { age_s: 0, run_status_age_s: 0 });
    const pPost = T.runProgress(postCs, NOW);
    t.eq(pPost.timer, '1:00');
    t.eq(pPost.fraction.toFixed(2), '0.50');
    t.eq(RV.runStatusText(postCs, NOW).includes('1:00 of about 2:00'), true);

    // Injecting uses acq_status_since -> polled_at against method_timings.inject_min (1.0 min)
    const injCs = mkCs({
        acq_status: 'INJECTING', stage: 'Injecting', run_time_min: null, run_time_at: null,
        acq_status_since: wall(GC - 30000), polled_at: wall(GC), method_timings: MT,
    }, { age_s: 0, run_status_age_s: 0 });
    const pInj = T.runProgress(injCs, NOW);
    t.eq(pInj.timer, '0:30');
    t.eq(pInj.fraction.toFixed(2), '0.50');

    // Getting ready (NOTREADY) closes against method_timings.notready_min (3.5 min = 210s)
    const nrCs = mkCs({
        acq_status: 'NOTREADY', stage: 'Getting ready (GC not ready yet)', run_time_min: null, run_time_at: null,
        acq_status_since: wall(GC - 105000), polled_at: wall(GC), method_timings: MT,
    }, { age_s: 0, run_status_age_s: 0 });
    const pNr = T.runProgress(nrCs, NOW);
    t.eq(pNr.timer, '1:45');
    t.eq(pNr.fraction.toFixed(2), '0.50');

    // Ready (idle) never shows a progress ring
    const idleCs = mkCs({
        acq_status: 'PRERUN', sequence_on: 0, pc_run: null, stage: 'Ready',
        run_time_min: null, run_time_at: null, acq_status_since: wall(GC - 60000), polled_at: wall(GC),
        method_timings: MT,
    }, { age_s: 0, run_status_age_s: 0 });
    const pIdle = T.runProgress(idleCs, NOW);
    t.eq(pIdle.fraction, null);
    t.eq(pIdle.timer, null);

    // v10.4.3: cardStage passes onVial during Getting ready even when current vial is null (between runs)
    const nrCard = T.cardStage({
        summary: {
            sequence_id: 3, state: 'NOTREADY', since: wall(GC - 105000), sequence_on: 1,
            run_status: {
                stage: 'Getting ready (GC not ready yet)',
                polled_at: wall(GC), age_s: 0, read_at: NOW,
                method_timings: MT,
            },
        },
        agentLive: true, name: 'GC-2', summarySeenAt: NOW, nowMs: NOW, view: null, current: null,
    });
    t.eq(!!nrCard && !!nrCard.onVial, true);
    t.eq(nrCard.onVial.fraction.toFixed(2), '0.50');
    t.eq(nrCard.onVial.timer, '1:45');
};
