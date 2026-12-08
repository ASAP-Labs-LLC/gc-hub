/* tray_logic.js (v9.6): the round sampler tray, as pure logic. The hub draws
   the GC's autosampler tray the way ChemStation's tray view does (GC-2's 100
   positions): a ring of spokes of 5 vials, vial 1 nearest the middle, the
   labels 5, 10 ... 100 at the spokes' outer ends, counted anticlockwise from
   about 7 o'clock (100 and 5 at 7-8 o'clock, 10/15 at the bottom, 25-45 up the
   right, 50-65 at the top, 70-95 down the left), a light line every 25. The
   tray turns so the vial being injected comes round to a fixed injector mark
   (at vial 1's spoke, where ChemStation draws its turret square); idle, it
   does not turn, so the picture is ChemStation's.

   Also the words: each vial's details (position, lab ID or "QC sample", its
   state and time, its sample) and the tracker line ("Vial 12 running · 8 done
   · 22 left · ends about 9:40 pm", "Idle · 30 vials loaded", "No sequence").
   The QC sample is never named: it rotates (CLAUDE.md). ChemStation's run status
   (v10.0.0's agent: its stage, RT, the run's likely length) is worded by GCRunView;
   runProgress (STAGE_FIELDS) reads only the ring's fraction and the middle's timer.

   No DOM: window.GCTrayLogic, module.exports for tests/js/tray_logic.test.js.
   Needs GCSequenceLogic and GCRunView (loaded first in the browser). The DOM
   is static/js/tray.js (GCTray). */
(function (root) {
    'use strict';
    const SL = root.GCSequenceLogic || (typeof require !== 'undefined' ? require('./sequence_logic.js') : null);
    const RV = root.GCRunView || (typeof require !== 'undefined' ? require('./run_view.js') : null);

    // the drawing, in SVG user units (viewBox -120 -120 240 240, the tray's middle at 0,0)
    const VIEW = 240;
    const R_OUT = 100;                    // the tray's rim
    const R_IN = 38;                      // the hole in the middle
    const RINGS = [47, 58, 69, 80, 91];   // a spoke's 5 positions, vial 1 of the spoke innermost
    const R_LABEL = 110;                  // the every-5 numbers, outside the rim
    const R_INJECTOR = 31;                // the fixed injector mark, at the hole's edge
    const PER_SPOKE = 5;
    const HOME = 234;                     // vial 1's spoke, degrees anticlockwise from 3 o'clock (ChemStation)
    const LINE_EVERY = 5;                 // spokes between the light lines (every 25 vials)
    const VIAL_R = 4.3;

    const round2 = (v) => Math.round(v * 100) / 100;
    function at(r, deg) {
        const a = deg * Math.PI / 180;
        return { x: round2(r * Math.cos(a)), y: round2(-r * Math.sin(a)) };   // SVG's y runs down
    }

    /** Where everything sits for a tray of `size` vials (1..150). */
    function geometry(size) {
        const n = Number.isInteger(size) && size > 0 ? size : 100;
        const spokes = Math.ceil(n / PER_SPOKE);
        const step = 360 / spokes;
        const gap = RINGS[0] * step * Math.PI / 180;             // the closest two vials, centre to centre
        const r = round2(Math.min(VIAL_R, gap * 0.43));
        const vials = [];
        for (let v = 1; v <= n; v++) {
            const spoke = Math.floor((v - 1) / PER_SPOKE);
            const ring = (v - 1) % PER_SPOKE;
            const angle = HOME + spoke * step;
            vials.push(Object.assign({ vial: v, spoke, ring, angle: round2(angle % 360) }, at(RINGS[ring], angle)));
        }
        const labels = [];
        for (let s = 0; s < spokes; s++) {
            const last = Math.min(n, (s + 1) * PER_SPOKE);
            if (last % 5 && last !== n) continue;
            labels.push(Object.assign({ text: String(last), vial: last, spoke: s }, at(R_LABEL, HOME + s * step)));
        }
        const lines = [];
        if (spokes >= 2 * LINE_EVERY) {
            for (let s = LINE_EVERY - 1; s < spokes; s += LINE_EVERY) {
                const a = HOME + (s + 0.5) * step;
                const p1 = at(R_IN, a);
                const p2 = at(R_OUT, a);
                lines.push({ x1: p1.x, y1: p1.y, x2: p2.x, y2: p2.y });
            }
        }
        return { size: n, spokes, step, vialR: r, view: VIEW, rOut: R_OUT, rIn: R_IN, rings: RINGS.slice(),
                 vials, labels, lines, injector: Object.assign({ angle: HOME }, at(R_INJECTOR, HOME)) };
    }

    /** How far the tray turns (degrees clockwise on screen) to bring `vial` to the injector. */
    function turnFor(vial, size) {
        if (!Number.isInteger(vial) || vial < 1) return 0;
        const g = geometry(size);
        if (vial > g.size) return 0;
        return round2(Math.floor((vial - 1) / PER_SPOKE) * g.step);
    }

    /** The turn equal to `target` (mod 360) closest to `prev`: the tray takes the short way round. */
    function nearestTurn(prev, target) {
        const p = typeof prev === 'number' && Number.isFinite(prev) ? prev : 0;
        return round2(target + 360 * Math.round((p - target) / 360));
    }

    const IN_FLIGHT = ['starting', 'running'];
    const STARTED = ['starting', 'running', 'ended', 'failed', 'refused', 'unknown', 'skipped'];
    const ACTIVE = ['starting', 'running', 'paused'];
    const live = (runs) => (runs || []).filter(r => r && r.state !== 'removed');
    const byPos = (a, b) => (a.position || 0) - (b.position || 0);

    /** The vial at the injector: the run in flight's, else (a sequence still on)
        the last one that started; null when idle (the tray does not turn). */
    function currentVial(view) {
        const v = view || {};
        const runs = live(v.runs).slice().sort(byPos);
        const cur = runs.find(r => IN_FLIGHT.includes(r.state));
        if (cur) return Number.isInteger(cur.vial) ? cur.vial : null;
        const seq = v.sequence;
        if (!seq || !ACTIVE.includes(seq.state)) return null;
        const started = runs.filter(r => STARTED.includes(r.state) && (r.started_at || r.ended_at) && Number.isInteger(r.vial));
        return started.length ? started[started.length - 1].vial : null;
    }

    /** Who a run is, in words: a sample's lab ID; never the QC sample's name. */
    function runLabel(run) {
        if (!run) return '';
        if (run.kind === 'qc') return 'QC sample';
        if (run.kind === 'blank') return 'Blank';
        if (run.kind === 'cal') return 'CAL standard';
        return String(run.name || '');
    }

    function ms(text) {
        const v = Date.parse(typeof text === 'string' ? text : '');
        return Number.isFinite(v) ? v : null;
    }

    /** vial -> {run, label, timeText, sampleId}: the run a vial shows (the one in
        flight, else the latest that started, else the first waiting). o =
        {nowMs, cycleMin, qcOnly, onHold}. */
    function vialRuns(view, o) {
        const opts = o || {};
        const runs = live(view && view.runs).slice().sort(byPos);
        const on = new Map();
        for (const r of runs) {
            if (!Number.isInteger(r.vial)) continue;
            if (!on.has(r.vial)) on.set(r.vial, []);
            on.get(r.vial).push(r);
        }
        const starts = RV && opts.nowMs !== undefined
            ? RV.plannedStarts(runs, { nowMs: opts.nowMs, cycleMin: opts.cycleMin, qcOnly: !!opts.qcOnly, onHold: !!opts.onHold })
            : new Map();
        const out = new Map();
        for (const [vial, list] of on) {
            const run = list.find(r => IN_FLIGHT.includes(r.state))
                || list.filter(r => STARTED.includes(r.state) && (r.started_at || r.ended_at)).pop()
                || list.find(r => r.state === 'waiting') || list[list.length - 1];
            let timeText = '';
            if (IN_FLIGHT.includes(run.state)) timeText = ms(run.started_at) !== null ? 'since ' + SL.clock12(ms(run.started_at)) : '';
            else if (ms(run.ended_at) !== null) timeText = 'ended ' + SL.clock12(ms(run.ended_at));
            else if (run.state === 'waiting' && starts.has(run.id)) timeText = 'starts about ' + SL.clock12(starts.get(run.id));
            const others = list.length > 1 ? list.length - 1 : 0;
            out.set(vial, { run, label: runLabel(run), timeText, others,
                            sampleId: Number.isInteger(run.sample_id) ? run.sample_id : null });
        }
        return out;
    }

    /** One vial's words for its name and the tip: "Vial 12: 26-1187, injecting now, since 9:12 pm". */
    function vialText(cell, detail) {
        const words = (RV && RV.STATE_WORDS[cell.state]) || cell.state || '';
        if (!detail) return 'Vial ' + cell.vial + ': ' + (cell.state === 'empty' ? 'empty' : words);
        const parts = [detail.label || 'a run', words];
        if (detail.timeText) parts.push(detail.timeText);
        if (detail.others) parts.push('and ' + detail.others + ' more run' + (detail.others === 1 ? '' : 's'));
        return 'Vial ' + cell.vial + ': ' + parts.filter(Boolean).join(', ');
    }

    function capital(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
    function plural(n, word) { return n + ' ' + word + (n === 1 ? '' : 's'); }

    /** The tracker line under the tray. t = {kind: 'active'|'draft'|null, view: GCRunView.fromSequenceView(...),
        qcOnly}. */
    function tracker(t, nowMs) {
        const v = t && t.view;
        const seq = v && v.sequence;
        if (!seq || !t.kind) return { text: 'No sequence', tone: 'idle' };
        const runs = live(v.runs);
        const loaded = new Set(runs.filter(r => Number.isInteger(r.vial)).map(r => r.vial)).size;
        if (t.kind === 'draft' || seq.state === 'draft') {
            return { text: 'Idle · ' + plural(loaded, 'vial') + ' loaded', tone: 'idle' };
        }
        if (seq.state === 'starting') return { text: 'Starting · ' + plural(loaded, 'vial') + ' loaded', tone: 'held' };
        const p = RV.progress(runs);
        const counts = [p.done + ' done', p.left + ' left'];
        const eta = v.eta || {};
        const fin = !eta.on_hold && seq.state !== 'paused' ? ms(eta.finish_at) : null;
        const ends = fin !== null ? 'ends about ' + SL.whenText(fin, nowMs) : null;
        const cur = runs.find(r => IN_FLIGHT.includes(r.state));
        if (cur) {
            const head = Number.isInteger(cur.vial) ? 'Vial ' + cur.vial + ' running' : 'Running';
            return { text: [head].concat(counts, ends ? [ends] : []).join(' · '), tone: 'run' };
        }
        if (seq.state === 'paused') return { text: ['Paused'].concat(counts).join(' · '), tone: 'held' };
        if (t.qcOnly) return { text: ['QC only · samples wait'].concat(counts).join(' · '), tone: 'held' };
        const reason = v.gate && v.gate.reason;
        if (reason && reason !== 'go' && reason !== 'run-in-progress' && RV.HOLD_WORDS[reason]) {
            return { text: [capital(RV.HOLD_WORDS[reason])].concat(counts, ends ? [ends] : []).join(' · '), tone: 'held' };
        }
        return { text: ['Between runs'].concat(counts, ends ? [ends] : []).join(' · '), tone: 'run' };
    }

    /** The cells (GCRunView.vialStates) of a tray answer (GET /api/instruments/<id>/tray), and
        the vial at the injector. t = {rack, qc_only, kind, view (the raw sequence view)}. */
    function fromTray(body, readAtMs) {
        const b = body && typeof body === 'object' ? body : {};
        const rack = Object.assign({}, SL.SETTINGS_DEFAULTS, b.rack || {});
        const view = b.view ? RV.fromSequenceView(b.view, readAtMs) : null;
        if (view && view.rack) Object.assign(rack, view.rack);
        return { kind: b.kind === 'active' || b.kind === 'draft' ? b.kind : null, rack, view,
                 qcOnly: b.qc_only === true, instrumentId: typeof b.instrument_id === 'string' ? b.instrument_id : null };
    }

    /** Keyboard: the vial an arrow, Home/End or PageUp/PageDown goes to from `vial`
        (round the tray), or null for any other key. */
    function stepVial(vial, key, size) {
        const n = Number.isInteger(size) && size > 0 ? size : 100;
        const v = Number.isInteger(vial) && vial >= 1 && vial <= n ? vial : 1;
        const wrap = (x) => ((x - 1) % n + n) % n + 1;
        switch (key) {
        case 'ArrowRight': case 'ArrowDown': return wrap(v + 1);
        case 'ArrowLeft': case 'ArrowUp': return wrap(v - 1);
        case 'PageDown': return wrap(v + PER_SPOKE);
        case 'PageUp': return wrap(v - PER_SPOKE);
        case 'Home': return 1;
        case 'End': return n;
        default: return null;
        }
    }

    /** The vial nearest a point in the tray's own (unturned) units, or null off the tray. */
    function nearestVial(geom, x, y) {
        const d = Math.hypot(x, y);
        if (d < geom.rIn - 4 || d > geom.rOut + 6) return null;
        let best = null;
        let bestD = Infinity;
        for (const p of geom.vials) {
            const dd = (p.x - x) * (p.x - x) + (p.y - y) * (p.y - y);
            if (dd < bestD) { bestD = dd; best = p.vial; }
        }
        return best;
    }

    // ── ADAPTER: the run status v10.0.0's agent reports (cs_status.RUN_STATUS_KEYS) ──
    // The words ("Data capture · 6:18 of about 11:36 · vial 1 (Blank)") are GCRunView's
    // runStatusText and the start's stageView: written once there. This reads only what the
    // round tray draws besides: the fraction of "of about N min" (the vial's ring, the bar,
    // the timeline's fill) and the m:ss timer in its middle. cs = GCRunView.fromChemstation's
    // {block, readAt, ageS}, or a card's {block: run_status (with polled_at), readAt}.
    const STAGE_FIELDS = { stage: 'stage', runMin: 'run_time_min', runAt: 'run_time_at', expectedMin: 'expected_run_min',
                           vial: 'vial', line: 'seq_line', polledAt: 'polled_at' };
    const SHORT_WORDS = { 'Data capture': 'Capture', 'Waiting for the GC to be ready': 'Not ready',
                          'Getting ready (GC not ready yet)': 'Getting ready', 'Post-run (processing the run)': 'Post-run',
                          Injecting: 'Injecting', Ready: 'Ready' };

    function mmss(sec) {
        const s = Math.max(0, Math.round(sec));
        return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
    }

    /** {words, short, vial, timer, fraction} for the tray, or null without a stage. */
    function runProgress(cs, nowMs) {
        const b = cs && cs.block;
        const stage = b && b[STAGE_FIELDS.stage];
        if (typeof stage !== 'string' || !stage) return null;
        const el = RV.runElapsedS(cs, nowMs);
        const exp = b[STAGE_FIELDS.expectedMin];
        const v = b[STAGE_FIELDS.vial];
        return { words: stage, short: SHORT_WORDS[stage] || null, vial: Number.isInteger(v) ? v : null,
                 timer: el !== null ? mmss(el) : null,
                 fraction: el !== null && typeof exp === 'number' && exp > 0 ? Math.max(0, Math.min(1, el / (exp * 60))) : null };
    }

    // v10.1.1: a lab-local wall time ("YYYY-MM-DD HH:MM:SS", or the hub's server_now with its
    // offset) as ms, compared only with another: the GC's polled_at and the hub's clock
    function wallMs(text) {
        const m = typeof text === 'string' && text.match(/^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)/);
        return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null;
    }

    /** Seconds since the GC's computer read this run status (its own polled_at), on the
        hub's clock: server_now (seen by the page at serverSeenAtMs) less polled_at, plus the
        time since; null when either is missing. Never from when the page first saw it. */
    function statusAgeS(runStatus, serverNow, serverSeenAtMs, nowMs) {
        const polled = wallMs(runStatus && runStatus.polled_at);
        const srv = wallMs(serverNow);
        if (polled === null || srv === null || typeof serverSeenAtMs !== 'number') return null;
        return Math.max(0, (srv - polled) / 1000 + Math.max(0, ((nowMs || 0) - serverSeenAtMs) / 1000));
    }

    /** The cards' (and the GC page's) stage line from /api/live's ChemStation summary:
        {text, fraction, onVial} or null. o = {summary, agentLive, name, serverNow,
        serverSeenAt, summarySeenAt, nowMs, view, current}. While the GC's agent isn't live,
        "<GC>'s computer isn't reporting." (no stage, timer, ring or bar): its last status
        would read as fresh. A status is aged from its own polled_at (statusAgeS). */
    function cardStage(o) {
        const s = (o && o.summary) || {};
        const onSeq = s.sequence_id !== null && s.sequence_id !== undefined;
        const start = onSeq ? RV.stageView(s.start_stage, o.nowMs, o.summarySeenAt) : null;
        const starting = !!(start && start.step !== 5);
        const hasRun = !!(s.run_status && s.run_status.stage);
        if (!starting && !hasRun) return null;
        if (!o.agentLive) return { text: (o.name || 'The GC') + "'s computer isn't reporting.", fraction: null, onVial: null };
        if (starting) return { text: start.text + (start.slow ? ' · ' + start.slow : ''), fraction: null, onVial: null };
        const age = statusAgeS(s.run_status, o.serverNow, o.serverSeenAt, o.nowMs);
        const cs = { block: s.run_status, readAt: age !== null ? o.nowMs - age * 1000 : o.summarySeenAt, ageS: 0 };
        const pr = runProgress(cs, o.nowMs);
        const text = RV.runStatusText(cs, o.nowMs, vialNamer(o.view));
        const cur = o.current;
        const mine = cur !== null && cur !== undefined && (pr.vial === null || pr.vial === cur);
        return { text, fraction: pr.fraction, onVial: mine ? Object.assign(pr, { text }) : null };
    }

    /** A vial's name in the status line: "the QC sample" (never its name), else the run's own. */
    function vialNamer(view) {
        return (vial) => {
            const runs = live(view && view.runs);
            const r = runs.find(x => x.vial === vial && IN_FLIGHT.includes(x.state)) || runs.find(x => x.vial === vial);
            if (!r) return null;
            return r.kind === 'qc' ? 'the QC sample' : runLabel(r);
        };
    }

    // Each vial state's look beyond its colour (review: never colour alone): the dot's
    // fill (none, a tint, solid), its ring, a mark inside it and its size. tray.css draws
    // these; tray.js puts the mark in. The builder's loaded/blank/qc/cal are "waiting"
    // (blank/qc/cal add the kind's ring); its clash is "problem".
    const WAITING = { fill: 'solid', ring: 'none', mark: 'none', size: 'normal' };
    const PROBLEM = { fill: 'tint', ring: 'thick', mark: 'bang', size: 'normal' };
    const STATE_CUES = {
        empty: { fill: 'none', ring: 'thin', mark: 'none', size: 'normal' },
        waiting: WAITING, loaded: WAITING, blank: WAITING, qc: WAITING, cal: WAITING,
        running: { fill: 'solid', ring: 'halo', mark: 'none', size: 'large' },
        done: { fill: 'tint', ring: 'thick', mark: 'check', size: 'normal' },
        'before-fail': { fill: 'tint', ring: 'thick', mark: 'dot', size: 'normal' },
        'qc-fail': { fill: 'solid', ring: 'none', mark: 'cross', size: 'normal' },
        'qc-only-wait': { fill: 'tint', ring: 'dashed', mark: 'none', size: 'normal' },
        problem: PROBLEM, clash: PROBLEM,
    };
    /** The mark inside a vial at (x, y) as an SVG path, or '' (r = the dot's radius). */
    function markPath(mark, x, y, r) {
        const k = (r || 4.3) / 4.3;
        const p = (dx, dy) => round2(x + dx * k) + ' ' + round2(y + dy * k);
        switch (mark) {
        case 'check': return 'M' + p(-2.1, 0.1) + 'L' + p(-0.6, 1.7) + 'L' + p(2.2, -1.5);
        case 'cross': return 'M' + p(-1.7, -1.7) + 'L' + p(1.7, 1.7) + 'M' + p(1.7, -1.7) + 'L' + p(-1.7, 1.7);
        case 'bang': return 'M' + p(0, -2.3) + 'L' + p(0, 0.5) + 'M' + p(0, 1.9) + 'L' + p(0, 2.0);
        case 'dot': return 'M' + p(-1, 0) + 'a' + round2(k) + ' ' + round2(k) + ' 0 1 0 ' + round2(2 * k) + ' 0' +
                           'a' + round2(k) + ' ' + round2(k) + ' 0 1 0 ' + round2(-2 * k) + ' 0';
        default: return '';
        }
    }

    const api = { VIEW, R_OUT, R_IN, RINGS, R_LABEL, R_INJECTOR, HOME, PER_SPOKE, STATE_CUES, markPath,
                  geometry, turnFor, nearestTurn,
                  currentVial, runLabel, vialRuns, vialText, tracker, fromTray, stepVial, nearestVial,
                  STAGE_FIELDS, runProgress, vialNamer, statusAgeS, cardStage };
    root.GCTrayLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
