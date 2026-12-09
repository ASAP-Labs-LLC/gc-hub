/* wallboard_logic.js: pure view-model logic for the Lab Wallboard (/wallboard).

   No DOM: window.GCWallboardLogic in the browser, module.exports in Node
   (tests/js/wallboard_logic.test.js). Combines each /api/instruments row with
   /api/live's chemstation summary (pc_run, seq_table, als_info, run_status,
   qc_only) using the hub's 90-second liveness rule. Every string returned is
   set with textContent by wallboard.js. */
(function (root) {
    'use strict';

    const SL = root.GCSequenceLogic || (typeof require !== 'undefined' ? require('./sequence_logic.js') : null);
    const LIVE_SECONDS = 90;
    const AGE_SHOWN_S = 50;
    const RUNNING_STATES = ['RUN', 'POSTRUN', 'INJECTING'];
    const CS_ERROR_STATES = ['ERROR', 'BREAK', 'no-chemstation', 'dde-error', 'cp-busy-stuck', 'disabled'];
    const AGENT_ERROR_STATES = ['hub-unreachable', 'auth-error', 'config-error'];

    const pad2 = (n) => String(n).padStart(2, '0');

    function isObj(v) {
        return !!v && typeof v === 'object' && !Array.isArray(v);
    }

    function str(v) {
        return typeof v === 'string' && v.trim() ? v.trim() : null;
    }

    function finiteNum(v) {
        return typeof v === 'number' && Number.isFinite(v);
    }

    function parseMs(text) {
        if (typeof text !== 'string' || !text) return null;
        const v = Date.parse(text);
        return Number.isFinite(v) ? v : null;
    }

    function localMs(text) {
        const m = typeof text === 'string' && text.match(/^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)$/);
        return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null;
    }

    function clockWords(sec) {
        const s = Math.max(0, Math.round(sec));
        return Math.floor(s / 60) + ':' + pad2(s % 60);
    }

    /** Local clock with seconds for the wallboard header, e.g. "1:05:09 pm". */
    function formatClock(nowMs) {
        const ms = finiteNum(nowMs) ? nowMs : Date.now();
        const d = new Date(ms);
        const h = d.getHours();
        return (h % 12 || 12) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds()) + ' ' + (h < 12 ? 'am' : 'pm');
    }

    /** Filter /api/instruments rows to enabled GCs only. */
    function enabledInstruments(list) {
        return (Array.isArray(list) ? list : []).filter(i => i && i.enabled !== false && i.enabled !== 0);
    }

    /** Hub's 90-second liveness rule: live flag + age since read_at. */
    function isAgentLive(agent, nowMs) {
        if (!isObj(agent) || agent.live !== true) return false;
        const age = agent.last_seen_age_s;
        if (!finiteNum(age)) return true;
        const at = agent.read_at;
        const extra = (finiteNum(at) && finiteNum(nowMs)) ? Math.max(0, (nowMs - at) / 1000) : 0;
        return (age + extra) <= LIVE_SECONDS;
    }

    function extractPromptText(raw) {
        if (typeof raw === 'string' && raw.trim()) return raw.trim();
        if (isObj(raw)) {
            return str(raw.message) || str(raw.text) || str(raw.title) || str(raw.prompt) || str(raw.dialog) || null;
        }
        return null;
    }

    /** Detect any open ChemStation prompt, modal dialog, or ALS fault on a live GC. */
    function detectPromptWarning(cs, name) {
        if (!isObj(cs)) return null;
        const direct = extractPromptText(cs.prompt_warning) || extractPromptText(cs.open_prompt) ||
            extractPromptText(cs.prompt) || extractPromptText(cs.open_dialog) ||
            extractPromptText(cs.dialog) || extractPromptText(cs.dialog_title);
        if (direct) {
            return /prompt|dialog|window|error report/i.test(direct)
                ? direct
                : 'ChemStation prompt open: ' + direct;
        }

        const rs = isObj(cs.run_status) ? cs.run_status : null;
        const als = isObj(cs.als_info) ? cs.als_info : (rs && isObj(rs.als_info) ? rs.als_info : null);
        if (als) {
            const alsPrompt = extractPromptText(als.prompt) || extractPromptText(als.open_prompt) ||
                extractPromptText(als.dialog) || extractPromptText(als.dialog_title) || extractPromptText(als.prompt_title);
            if (alsPrompt) {
                return /prompt|dialog|window/i.test(alsPrompt)
                    ? alsPrompt
                    : 'ChemStation prompt open: ' + alsPrompt;
            }
            if (als.prompt_open === true || als.dialog_open === true || als.modal === true || als.prompt === true || als.dialog === true) {
                const msg = str(als.message) || str(als.detail);
                return msg ? 'ChemStation prompt open: ' + msg : 'A ChemStation prompt is open on ' + name + "'s computer.";
            }
            const alsErr = str(als.error) || str(als.fault) || str(als.warning) || str(als.alert);
            if (alsErr) return 'Autosampler alert: ' + alsErr;
        }

        if (rs) {
            const rsPrompt = extractPromptText(rs.prompt) || extractPromptText(rs.open_prompt) || extractPromptText(rs.dialog);
            if (rsPrompt) {
                return /prompt|dialog|window/i.test(rsPrompt) ? rsPrompt : 'ChemStation prompt open: ' + rsPrompt;
            }
        }

        if (isObj(cs.start_stage) && typeof cs.start_stage.slow === 'string' &&
            /prompt|dialog|window|error report/i.test(cs.start_stage.slow)) {
            return cs.start_stage.slow.trim();
        }

        if (cs.state === 'cp-busy-stuck') {
            return 'ChemStation has been busy for over a minute (check for an open prompt).';
        }
        return null;
    }

    function rowDisplayName(row) {
        if (!isObj(row)) return '';
        if (row.kind === 'qc') return 'the QC sample';
        if (row.kind === 'blank') return 'Blank';
        if (row.kind === 'cal') return 'CAL standard';
        return str(row.name) || str(row.sample_name) || str(row.sample) || str(row.lab_id) || '';
    }

    function formatRowBrief(row) {
        if (!isObj(row)) return '';
        const vial = Number.isInteger(row.vial) ? 'vial ' + row.vial : '';
        const label = rowDisplayName(row);
        if (vial && label) return vial + ' (' + label + ')';
        return vial || label;
    }

    /** Summarize seq_table progress & next upcoming run. */
    function summarizeSeqTable(seqTable, runStatus) {
        if (!seqTable) return '';
        const rs = isObj(runStatus) ? runStatus : {};
        let rows = [];
        let total = 0;
        let curLine = Number.isInteger(rs.seq_line) && rs.seq_line > 0 ? rs.seq_line : null;
        let remaining = null;
        let nextRow = null;

        if (Array.isArray(seqTable)) {
            rows = seqTable.filter(isObj);
            total = rows.length;
        } else if (isObj(seqTable)) {
            if (Array.isArray(seqTable.rows)) rows = seqTable.rows.filter(isObj);
            else if (Array.isArray(seqTable.upcoming)) rows = seqTable.upcoming.filter(isObj);
            if (Number.isInteger(seqTable.total) && seqTable.total >= 0) total = seqTable.total;
            else if (Number.isInteger(seqTable.count) && seqTable.count >= 0) total = seqTable.count;
            else total = rows.length;
            if (Number.isInteger(seqTable.current_line) && seqTable.current_line > 0) curLine = seqTable.current_line;
            else if (Number.isInteger(seqTable.line) && seqTable.line > 0) curLine = seqTable.line;
            if (Number.isInteger(seqTable.remaining) && seqTable.remaining >= 0) remaining = seqTable.remaining;
            if (Array.isArray(seqTable.upcoming) && seqTable.upcoming.length) nextRow = seqTable.upcoming[0];
        } else {
            return '';
        }

        if (!nextRow && rows.length) {
            nextRow = rows.find(r => r.state === 'waiting') || null;
            if (!nextRow && curLine !== null) {
                nextRow = rows.find(r => Number.isInteger(r.line) && r.line === curLine + 1) ||
                    (curLine < rows.length ? rows[curLine] : null);
            }
        }
        if (remaining === null) {
            const waitingCount = rows.filter(r => r.state === 'waiting').length;
            if (waitingCount > 0) remaining = waitingCount;
            else if (curLine !== null && total > 0) remaining = Math.max(0, total - curLine);
        }

        const parts = [];
        if (curLine !== null && total > 0) {
            parts.push('Line ' + curLine + ' of ' + total);
        } else if (remaining !== null && remaining > 0) {
            parts.push(remaining + ' upcoming');
        } else if (total > 0) {
            parts.push(total + ' run' + (total === 1 ? '' : 's') + ' in table');
        }

        const nextBrief = formatRowBrief(nextRow);
        if (nextBrief) parts.push('next ' + nextBrief);
        else if (curLine !== null && total > 0 && curLine >= total) parts.push('last run');

        return parts.join(' · ');
    }

    /** Compute live run stage text & progress fraction (0..1 or null) for a wallboard card. */
    function stageProgress(csSummary, live, nowMs) {
        if (!live || !isObj(csSummary)) return null;
        const rs = isObj(csSummary.run_status) ? csSummary.run_status : null;
        if (!rs || !str(rs.stage)) return null;
        const stage = str(rs.stage);
        const now = finiteNum(nowMs) ? nowMs : Date.now();
        const baseAge = finiteNum(rs.age_s) ? rs.age_s : 0;
        const extra = finiteNum(rs.read_at) ? Math.max(0, (now - rs.read_at) / 1000) : 0;
        const age = baseAge + extra;

        let elapsedS = null;
        if (finiteNum(rs.run_time_min)) {
            const at = localMs(rs.run_time_at);
            const polled = localMs(rs.polled_at);
            const lag = at !== null && polled !== null ? Math.max(0, (polled - at) / 1000) : 0;
            elapsedS = rs.run_time_min * 60 + lag + (age > AGE_SHOWN_S ? 0 : age);
        }

        let fraction = null;
        const parts = [stage];
        if (elapsedS !== null) {
            let timing = clockWords(elapsedS);
            if (finiteNum(rs.expected_run_min) && rs.expected_run_min > 0) {
                timing += ' of ~' + clockWords(rs.expected_run_min * 60);
                fraction = Math.max(0, Math.min(1, elapsedS / (rs.expected_run_min * 60)));
            }
            parts.push(timing);
        }
        if (Number.isInteger(rs.vial)) parts.push('vial ' + rs.vial);
        return { text: parts.join(' · '), fraction };
    }

    function buildQcBadge(inst, cs) {
        const s = isObj(cs) ? cs : {};
        if (s.qc_only === true || s.gate_reason === 'qc-only') {
            return { text: 'QC only', tone: 'error' };
        }
        if (s.gate_reason === 'waiting-qc') {
            return { text: 'Waiting for QC', tone: 'held' };
        }
        if (s.gate_reason === 'no-limits') {
            return { text: 'No QC limits', tone: 'error' };
        }
        const lastQc = isObj(s.last_qc) ? s.last_qc : (isObj(inst && inst.last_qc) ? inst.last_qc : null);
        if (lastQc && str(lastQc.outcome)) {
            const out = str(lastQc.outcome).toLowerCase();
            const when = SL && lastQc.injection_dt ? SL.hubClock(lastQc.injection_dt) : '';
            if (out === 'pass') return { text: 'QC passed' + (when ? ' ' + when : ''), tone: 'final' };
            if (out === 'fail') return { text: 'QC failed' + (when ? ' ' + when : ''), tone: 'error' };
        }
        const status = str(s.qc_status) || str(inst && inst.qc_status);
        if (status === 'pass') return { text: 'QC passed', tone: 'final' };
        if (status === 'fail') return { text: 'QC failed', tone: 'error' };
        return null;
    }

    /** Build the wallboard card model for one GC.
        -> { id, name, live, tone: 'run'|'held'|'error'|'idle', badge, detail,
             qcBadge, promptWarning, hasActiveRun } */
    function cardModel(inst, csSummary, nowMs) {
        const i = isObj(inst) ? inst : {};
        const s = isObj(csSummary) ? csSummary : {};
        const now = finiteNum(nowMs) ? nowMs : Date.now();
        const id = str(i.id) || '';
        const name = str(i.name) || id || 'GC';
        const agent = isObj(i.agent) ? i.agent : null;
        const live = isAgentLive(agent, now);
        const qcBadge = buildQcBadge(i, s);

        if (!live) {
            return {
                id, name, live: false,
                tone: 'error',
                badge: 'Offline',
                detail: name + "'s computer isn't reporting",
                qcBadge,
                promptWarning: null,
                hasActiveRun: false,
            };
        }

        const rs = isObj(s.run_status) ? s.run_status : null;
        const als = isObj(s.als_info) ? s.als_info : (rs && isObj(rs.als_info) ? rs.als_info : null);
        const seqTable = s.seq_table || (rs && rs.seq_table) || null;
        const pcKind = s.pc_run === 'sequence' || s.pc_run === 'run' ? s.pc_run : null;
        const gateReason = str(s.gate_reason);
        const hasHubSeq = s.sequence_id !== null && s.sequence_id !== undefined;
        const stageName = rs ? str(rs.stage) : null;
        const stageActive = !!(stageName && stageName !== 'Ready' && stageName !== 'Idle');
        const acqRunning = RUNNING_STATES.includes(s.state);
        const hubRunning = hasHubSeq && (!gateReason || gateReason === 'go' || gateReason === 'run-in-progress');
        const hasActiveRun = !!(pcKind || s.sequence_on === 1 || acqRunning || stageActive || hubRunning);

        const promptWarning = detectPromptWarning(s, name);
        const agentState = agent ? (agent.status || agent.state) : null;
        const agentErr = !!(agent && (AGENT_ERROR_STATES.includes(agentState) || str(agent.last_error)));
        const csErr = typeof s.state === 'string' && CS_ERROR_STATES.includes(s.state);

        // Determine tone & state badge
        let tone = 'idle';
        let badge = 'Idle';

        if (promptWarning) {
            tone = 'error';
            badge = /^Autosampler alert:/i.test(promptWarning) ? 'Autosampler alert' : 'Prompt open';
        } else if (csErr) {
            tone = 'error';
            if (s.state === 'no-chemstation') badge = 'ChemStation closed';
            else if (s.state === 'dde-error') badge = 'Bridge error';
            else if (s.state === 'disabled') badge = 'Bridge off';
            else badge = 'ChemStation error';
        } else if (agentErr) {
            tone = 'error';
            badge = 'Agent error';
        } else if (gateReason === 'needs-a-person') {
            tone = 'error';
            badge = 'Needs attention';
        } else if (gateReason === 'no-limits') {
            tone = 'error';
            badge = 'No QC limits';
        } else if (s.qc_only === true || gateReason === 'qc-only') {
            tone = 'held';
            badge = hasActiveRun ? 'QC only · Running' : 'QC only';
        } else if (hasActiveRun) {
            tone = 'run';
            if (pcKind === 'sequence') badge = 'Running at GC';
            else if (pcKind === 'run') badge = 'Single run at GC';
            else badge = 'Running';
        } else if (agentState === 'paused' || gateReason === 'paused') {
            tone = 'held';
            badge = 'Paused';
        } else if (gateReason === 'waiting-qc') {
            tone = 'held';
            badge = 'Waiting for QC';
        } else if (gateReason === 'control-off') {
            tone = 'held';
            badge = 'Remote control off';
        } else if (isObj(s.start_stage) && s.start_stage.n && s.start_stage.n !== 5 && hasHubSeq) {
            tone = 'held';
            badge = 'Starting';
        } else {
            tone = 'idle';
            badge = (s.state === 'PRERUN' || s.state === 'READY') ? 'Ready' : 'Idle';
        }

        // Build upcoming / progress detail summary
        const parts = [];
        const sp = stageProgress(s, true, now);
        if (sp && sp.text) {
            parts.push(sp.text);
        } else if (pcKind) {
            const head = pcKind === 'run' ? 'Single run at GC' : 'Sequence running at GC';
            const df = str(s.pc_data_file);
            parts.push(df ? head + ' · ' + df : head);
        } else if (isObj(s.start_stage) && str(s.start_stage.text) && s.start_stage.n !== 5 && hasHubSeq) {
            parts.push(str(s.start_stage.text));
        }

        const tableText = summarizeSeqTable(seqTable, rs);
        if (tableText) parts.push(tableText);

        const finMs = isObj(s.eta) && !s.eta.on_hold ? parseMs(s.eta.finish_at) : null;
        if (finMs !== null && SL) {
            parts.push('done ~' + SL.whenText(finMs, now));
        }

        if (!parts.length) {
            if (agentErr && str(agent.last_error)) {
                parts.push(str(agent.last_error));
            } else if (s.state === 'no-chemstation') {
                parts.push('ChemStation is not running on ' + name + "'s computer");
            } else if (s.qc_only === true || gateReason === 'qc-only') {
                parts.push('Customer samples wait until QC passes');
            } else if (gateReason === 'paused') {
                parts.push('Sequence paused');
            } else if (gateReason === 'waiting-qc') {
                parts.push('Waiting for QC verdict before next sample');
            } else if (gateReason === 'needs-a-person') {
                parts.push('A run needs an operator decision');
            } else if (als && str(als.status) && !/^ready$|^idle$/i.test(str(als.status))) {
                parts.push('ALS ' + str(als.status));
            } else if (finiteNum(i.today) && i.today > 0) {
                parts.push(i.today + ' sample' + (i.today === 1 ? '' : 's') + ' today');
            } else {
                parts.push('No active sequence');
            }
        }

        return {
            id,
            name,
            live: true,
            tone,
            badge,
            detail: parts.join(' · '),
            qcBadge,
            promptWarning,
            hasActiveRun,
        };
    }

    const api = {
        LIVE_SECONDS,
        cardModel,
        stageProgress,
        summarizeSeqTable,
        detectPromptWarning,
        isAgentLive,
        enabledInstruments,
        formatClock,
    };
    root.GCWallboardLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
