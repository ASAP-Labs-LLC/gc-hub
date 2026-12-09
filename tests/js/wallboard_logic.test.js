// wallboard_logic.js: pure view-model rules for the Lab Wallboard.
const assert = require('assert');
const WL = require('../../static/js/wallboard_logic.js');

const NOW = new Date(2026, 11, 9, 13, 30, 0).getTime(); // Dec 9, 2026 1:30:00 pm local

function liveInst(overrides) {
    return Object.assign({
        id: 'gc1',
        name: 'GC-1',
        enabled: true,
        today: 8,
        held: 0,
        agent: { live: true, last_seen: '2026-12-09T13:29:50Z', last_seen_age_s: 10, read_at: NOW - 5000, status: 'idle' },
    }, overrides || {});
}

module.exports = (t) => {
    // ── Offline / missing / stale agents ────────────────────────────────────
    const offline = WL.cardModel(
        liveInst({ agent: { live: false, last_seen: '2026-12-09T13:00:00Z', last_seen_age_s: 1800, read_at: NOW } }),
        { state: 'RUN', run_status: { stage: 'Data capture', vial: 5 }, als_info: { prompt: 'Old prompt' } },
        NOW,
    );
    t.eq(offline.id, 'gc1');
    t.eq(offline.name, 'GC-1');
    t.eq(offline.live, false);
    t.eq(offline.tone, 'error');
    t.eq(offline.badge, 'Offline');
    t.eq(offline.detail, "GC-1's computer isn't reporting");
    t.eq(offline.hasActiveRun, false);
    t.eq(offline.promptWarning, null);
    t.eq(offline.qcBadge, null);

    // Agent missing entirely
    const noAgent = WL.cardModel({ id: 'gc2', name: 'GC-2', enabled: true, agent: null }, null, NOW);
    t.eq(noAgent.live, false);
    t.eq(noAgent.tone, 'error');
    t.eq(noAgent.detail, "GC-2's computer isn't reporting");
    t.eq(noAgent.hasActiveRun, false);

    // Agent aged past 90s on browser clock since read_at
    const stale = WL.cardModel(
        liveInst({ name: 'GC-3', agent: { live: true, last_seen: '2026-12-09T13:28:00Z', last_seen_age_s: 50, read_at: NOW - 45000 } }),
        { state: 'RUN', sequence_on: 1 },
        NOW,
    );
    t.eq(stale.live, false);
    t.eq(stale.tone, 'error');
    t.eq(stale.detail, "GC-3's computer isn't reporting");
    t.eq(stale.hasActiveRun, false);

    // Offline agent still keeps QC-only badge visible
    const offlineQcOnly = WL.cardModel(
        liveInst({ agent: { live: false, last_seen_age_s: 300 } }),
        { qc_only: true },
        NOW,
    );
    t.eq(offlineQcOnly.live, false);
    t.eq(offlineQcOnly.qcBadge, { text: 'QC only', tone: 'error' });

    // ── Active hub sequence run ─────────────────────────────────────────────
    const finIso = new Date(NOW + 45 * 60000).toISOString();
    const hubRun = WL.cardModel(
        liveInst(),
        {
            state: 'RUN',
            sequence_id: 12,
            gate_reason: 'run-in-progress',
            run_status: { stage: 'Data capture', run_time_min: 6.0, expected_run_min: 12.0, vial: 14, seq_line: 4, age_s: 5, read_at: NOW },
            eta: { finish_at: finIso, on_hold: false },
            last_qc: { outcome: 'pass', injection_dt: '2026-12-09 12:10:00' },
        },
        NOW,
    );
    t.eq(hubRun.live, true);
    t.eq(hubRun.tone, 'run');
    t.eq(hubRun.badge, 'Running');
    t.eq(hubRun.hasActiveRun, true);
    t.eq(hubRun.promptWarning, null);
    t.eq(hubRun.qcBadge, { text: 'QC passed 12:10 pm', tone: 'final' });
    assert.ok(hubRun.detail.includes('Data capture'));
    assert.ok(hubRun.detail.includes('vial 14'));
    assert.ok(hubRun.detail.includes('done ~'));

    // ── PC-started sequence with seq_table upcoming rows ────────────────────
    const pcSeq = WL.cardModel(
        liveInst({ id: 'gc2', name: 'GC-2' }),
        {
            state: 'RUN',
            pc_run: 'sequence',
            pc_data_file: 'GC2_R004',
            sequence_on: 1,
            run_status: { stage: 'Injecting', vial: 8, seq_line: 2, age_s: 2, read_at: NOW },
            seq_table: {
                total: 10,
                current_line: 2,
                rows: [
                    { line: 1, vial: 1, name: 'Blank', kind: 'blank' },
                    { line: 2, vial: 8, name: '26-101', kind: 'sample' },
                    { line: 3, vial: 9, name: '26-102', kind: 'sample' },
                ],
            },
        },
        NOW,
    );
    t.eq(pcSeq.tone, 'run');
    t.eq(pcSeq.badge, 'Running at GC');
    t.eq(pcSeq.hasActiveRun, true);
    assert.ok(pcSeq.detail.includes('Line 2 of 10'));
    assert.ok(pcSeq.detail.includes('vial 9 (26-102)'));

    // seq_table as plain array with next row being QC (never exposes hardcoded QC name)
    const pcArrayTable = WL.cardModel(
        liveInst(),
        {
            state: 'RUN',
            pc_run: 'run',
            run_status: { stage: 'Post-run', vial: 5, seq_line: 1 },
            seq_table: [
                { line: 1, vial: 5, name: '26-200', kind: 'sample' },
                { line: 2, vial: 2, name: 'QC-Lot', kind: 'qc' },
            ],
        },
        NOW,
    );
    t.eq(pcArrayTable.tone, 'run');
    t.eq(pcArrayTable.badge, 'Single run at GC');
    t.eq(pcArrayTable.hasActiveRun, true);
    assert.ok(pcArrayTable.detail.includes('Line 1 of 2'));
    assert.ok(pcArrayTable.detail.includes('the QC sample'));

    // Nested run_status.seq_table + run_status.als_info (cs_status._live_run_status shape)
    const nested = WL.cardModel(
        liveInst({ id: 'gc2', name: 'GC-2' }),
        {
            state: 'RUN',
            pc_run: 'sequence',
            sequence_on: 1,
            run_status: {
                stage: 'Data capture',
                run_time_min: 4.5,
                expected_run_min: 11.5,
                vial: 6,
                seq_line: 2,
                age_s: 3,
                read_at: NOW,
                seq_table: {
                    name: 'DAILY.S',
                    current_line: 2,
                    total: 5,
                    rows: [
                        { line: 1, vial: 1, name: 'Blank', state: 'ended' },
                        { line: 2, vial: 6, name: '26-501', state: 'running' },
                        { line: 3, vial: 7, name: '26-502', state: 'waiting' },
                    ],
                },
                als_info: { post_washes_a: 3, post_washes_b: 3, slow_plunger: false, sample_overlap: false, recommended_abort_wait_s: 45 },
            },
        },
        NOW,
    );
    t.eq(nested.tone, 'run');
    t.eq(nested.hasActiveRun, true);
    t.eq(nested.promptWarning, null);
    assert.ok(nested.detail.includes('Line 2 of 5'));
    assert.ok(nested.detail.includes('vial 7 (26-502)'));

    // ── Open ChemStation prompt & ALS warnings ──────────────────────────────
    const promptCard = WL.cardModel(
        liveInst({ name: 'GC-1' }),
        {
            state: 'RUN',
            sequence_on: 1,
            als_info: { prompt: 'Sampler Module Error Report', vial: 14 },
        },
        NOW,
    );
    t.eq(promptCard.tone, 'error');
    t.eq(promptCard.badge, 'Prompt open');
    assert.ok(promptCard.promptWarning && promptCard.promptWarning.includes('Sampler Module Error Report'));

    const alsErr = WL.cardModel(
        liveInst(),
        {
            state: 'PRERUN',
            als_info: { error: 'Vial missing at turret position 14' },
        },
        NOW,
    );
    t.eq(alsErr.tone, 'error');
    assert.ok(alsErr.promptWarning && alsErr.promptWarning.includes('Vial missing'));

    const alsBoolPrompt = WL.cardModel(
        liveInst({ name: 'GC-4' }),
        {
            state: 'PRERUN',
            als_info: { prompt_open: true },
        },
        NOW,
    );
    t.eq(alsBoolPrompt.tone, 'error');
    t.eq(alsBoolPrompt.badge, 'Prompt open');
    assert.ok(alsBoolPrompt.promptWarning && alsBoolPrompt.promptWarning.includes('GC-4'));

    const normalAls = WL.cardModel(
        liveInst(),
        {
            state: 'PRERUN',
            sequence_on: 0,
            als_info: { status: 'Ready', tray_size: 100 },
        },
        NOW,
    );
    t.eq(normalAls.promptWarning, null);
    t.eq(normalAls.tone, 'idle');

    // start_stage slow prompt wait
    const stagePrompt = WL.cardModel(
        liveInst(),
        {
            state: 'PRERUN',
            sequence_id: 7,
            start_stage: { n: 4, text: 'Waiting for ChemStation', slow: 'ChemStation has a prompt open at the PC' },
        },
        NOW,
    );
    t.eq(stagePrompt.tone, 'error');
    t.eq(stagePrompt.badge, 'Prompt open');
    assert.ok(stagePrompt.promptWarning.includes('prompt open'));

    // ── QC-only and held states ─────────────────────────────────────────────
    const qcOnlyIdle = WL.cardModel(
        liveInst(),
        { state: 'PRERUN', qc_only: true, gate_reason: 'qc-only' },
        NOW,
    );
    t.eq(qcOnlyIdle.tone, 'held');
    t.eq(qcOnlyIdle.badge, 'QC only');
    t.eq(qcOnlyIdle.qcBadge, { text: 'QC only', tone: 'error' });
    t.eq(qcOnlyIdle.hasActiveRun, false);

    const qcOnlyRunning = WL.cardModel(
        liveInst(),
        { state: 'RUN', qc_only: true, run_status: { stage: 'Data capture', vial: 2 } },
        NOW,
    );
    t.eq(qcOnlyRunning.tone, 'held');
    t.eq(qcOnlyRunning.badge, 'QC only · Running');
    t.eq(qcOnlyRunning.qcBadge, { text: 'QC only', tone: 'error' });
    t.eq(qcOnlyRunning.hasActiveRun, true);

    const waitingQc = WL.cardModel(
        liveInst(),
        { state: 'PRERUN', sequence_id: 9, gate_reason: 'waiting-qc' },
        NOW,
    );
    t.eq(waitingQc.tone, 'held');
    t.eq(waitingQc.badge, 'Waiting for QC');
    t.eq(waitingQc.qcBadge, { text: 'Waiting for QC', tone: 'held' });

    const paused = WL.cardModel(
        liveInst(),
        { state: 'PRERUN', sequence_id: 9, gate_reason: 'paused' },
        NOW,
    );
    t.eq(paused.tone, 'held');
    t.eq(paused.badge, 'Paused');

    const needsPerson = WL.cardModel(
        liveInst(),
        { state: 'PRERUN', sequence_id: 9, gate_reason: 'needs-a-person' },
        NOW,
    );
    t.eq(needsPerson.tone, 'error');
    t.eq(needsPerson.badge, 'Needs attention');

    // ── ChemStation / agent errors ──────────────────────────────────────────
    const closedCs = WL.cardModel(liveInst(), { state: 'no-chemstation' }, NOW);
    t.eq(closedCs.tone, 'error');
    t.eq(closedCs.badge, 'ChemStation closed');
    t.eq(closedCs.hasActiveRun, false);

    const agentErr = WL.cardModel(
        liveInst({ agent: { live: true, last_seen: '2026-12-09T13:29:50Z', last_seen_age_s: 5, read_at: NOW, last_error: 'disk full' } }),
        { state: 'PRERUN' },
        NOW,
    );
    t.eq(agentErr.tone, 'error');
    t.eq(agentErr.badge, 'Agent error');

    // ── Idle / Ready live GC ────────────────────────────────────────────────
    const ready = WL.cardModel(liveInst({ today: 12 }), { state: 'PRERUN', sequence_on: 0 }, NOW);
    t.eq(ready.live, true);
    t.eq(ready.tone, 'idle');
    t.eq(ready.badge, 'Ready');
    t.eq(ready.hasActiveRun, false);
    assert.ok(ready.detail.includes('12 samples today'));

    const idleNoCs = WL.cardModel(liveInst({ today: 0 }), null, NOW);
    t.eq(idleNoCs.live, true);
    t.eq(idleNoCs.tone, 'idle');
    t.eq(idleNoCs.badge, 'Idle');
    t.eq(idleNoCs.hasActiveRun, false);

    // ── Helpers: stageProgress, enabledInstruments, formatClock ─────────────
    t.eq(WL.stageProgress({ run_status: { stage: 'Data capture', run_time_min: 6, expected_run_min: 12, vial: 3, age_s: 0, read_at: NOW } }, false, NOW), null);
    const sp = WL.stageProgress({
        run_status: { stage: 'Data capture', run_time_min: 6, expected_run_min: 12, vial: 3, age_s: 0, read_at: NOW },
    }, true, NOW);
    assert.ok(sp && sp.text.includes('Data capture') && sp.text.includes('6:00') && sp.text.includes('vial 3'));
    t.eq(sp.fraction, 0.5);

    t.eq(WL.enabledInstruments([
        { id: 'gc1', enabled: true },
        { id: 'gc2', enabled: false },
        { id: 'gc3', enabled: 0 },
        { id: 'gc4', enabled: 1 },
    ]).map(x => x.id), ['gc1', 'gc4']);

    t.eq(WL.formatClock(new Date(2026, 11, 9, 13, 5, 9).getTime()), '1:05:09 pm');
    t.eq(WL.formatClock(new Date(2026, 11, 9, 0, 0, 0).getTime()), '12:00:00 am');

    // ── v10.4.2: idle stages suppressed, method_timings phases, PC ETA & QC name hygiene ──
    t.eq(WL.stageProgress({ run_status: { stage: 'Ready', polled_at: '2026-12-09 13:30:00' } }, true, NOW), null);
    t.eq(WL.stageProgress({ run_status: { stage: 'Idle', polled_at: '2026-12-09 13:30:00' } }, true, NOW), null);

    // Post-run phase uses method_timings.postrun_min and phase='postrun'
    const postSp = WL.stageProgress({
        since: '2026-12-09 13:29:00',
        run_status: {
            stage: 'Post-run',
            polled_at: '2026-12-09 13:30:00',
            vial: 12,
            age_s: 0,
            read_at: NOW,
            method_timings: { run_min: 11.6, postrun_min: 2.0, notready_min: 3.5, inject_min: 0.88 },
        },
    }, true, NOW);
    assert.ok(postSp);
    t.eq(postSp.stage, 'Post-run');
    t.eq(postSp.phase, 'postrun');
    t.eq(postSp.fraction, 0.5);
    t.eq(postSp.timing, '1:00 / ~2:00');
    t.eq(postSp.subtext, 'Vial 12');

    // Getting ready uses method_timings.notready_min and phase='notready'
    const nrSp = WL.stageProgress({
        since: '2026-12-09 13:28:15',
        run_status: {
            stage: 'Getting ready (GC not ready yet)',
            polled_at: '2026-12-09 13:30:00',
            age_s: 0,
            read_at: NOW,
            method_timings: { run_min: 9.6, postrun_min: 2.0, notready_min: 3.5, inject_min: 1.0 },
        },
    }, true, NOW);
    assert.ok(nrSp);
    t.eq(nrSp.phase, 'notready');
    t.eq(nrSp.fraction, 0.5);

    // seq_table without explicit kind normalizes AF26/BLANK to plain English and estimates PC ETA
    const pcWithMt = WL.cardModel(
        liveInst({ id: 'gc2', name: 'GC-2' }),
        {
            state: 'RUN',
            pc_run: 'sequence',
            pc_data_file: '120826-44447.D',
            sequence_on: 1,
            run_status: {
                stage: 'Data capture',
                run_time_min: 5.8,
                expected_run_min: 11.6,
                vial: 47,
                seq_line: 47,
                age_s: 0,
                read_at: NOW,
                method_timings: { run_min: 11.6, postrun_min: 2.0, notready_min: 3.5, inject_min: 0.88 },
                seq_table: {
                    name: 'DEF_GC1.S',
                    total: 89,
                    current_line: 47,
                    rows: [
                        { line: 47, vial: 47, name: '120826-44447', state: 'running' },
                        { line: 48, vial: 48, name: 'AF26', state: 'waiting' },
                        { line: 49, vial: 49, name: 'BLANK', state: 'waiting' },
                    ],
                },
            },
        },
        NOW,
    );
    assert.ok(pcWithMt.stage);
    t.eq(pcWithMt.stage.subtext, 'Vial 47 · 120826-44447');
    t.eq(pcWithMt.stage.fraction, 0.5);
    assert.ok(pcWithMt.seq);
    t.eq(pcWithMt.seq.nextText, 'Vial 48 · the QC sample');
    assert.ok(!pcWithMt.seq.nextText.includes('AF26'));
    assert.ok(pcWithMt.etaText && pcWithMt.etaText.startsWith('~'));
};
