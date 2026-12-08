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
   The QC sample is never named: it rotates (CLAUDE.md). And ChemStation's live
   stage with a timer ("Data capture · 6:18 of about 11:36 · vial 1 (Blank)"),
   read through one adapter (liveStage, STAGE_FIELDS) until v9.5.2's fields land.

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
                 qcOnly: b.qc_only === true, instrumentId: typeof b.instrument_id === 'string' ? b.instrument_id : null,
                 chemstation: b.chemstation && typeof b.chemstation === 'object' ? b.chemstation : null };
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

    // ── ADAPTER: ChemStation's live stage and its timer ─────────────────────────
    // The ONE place that reads the stage fields of the hub's ChemStation status
    // (GET /api/instruments/<id>/chemstation, cs_status.status; also the tray answer's
    // `chemstation`). v9.5.2 adds them (the agent parses ChemStation's log: its stages
    // and RT= lines): until their names land these are PLACEHOLDERS, looked for at the
    // status's top level, then in its `block`. Wiring the real names is this one line.
    const STAGE_FIELDS = { stage: 'stage', runMin: 'run_time_min', expectedMin: 'expected_min', vial: 'vial', line: 'line' };
    // Before v9.5.2 (and from an older agent) the stage is ChemStation's own state, timed
    // from when it began (cs_status's `state` and `time_in_state_s`).
    const STAGE_WORDS = {
        run: 'Data capture', capture: 'Data capture', 'data-capture': 'Data capture', RUN: 'Data capture',
        injecting: 'Injecting', INJECTING: 'Injecting',
        'not-ready': 'Waiting for the GC to be ready', notready: 'Waiting for the GC to be ready', NOTREADY: 'Waiting for the GC to be ready',
        'post-run': 'Post-run (processing the run)', postrun: 'Post-run (processing the run)', POSTRUN: 'Post-run (processing the run)',
        'pre-run': 'Ready', prerun: 'Ready', PRERUN: 'Ready', ready: 'Ready',
    };
    const TIMED = ['Data capture', 'Injecting', 'Waiting for the GC to be ready'];
    // the status comes with the agent's 30 s heartbeat: say how old it is only past about two
    const STALE_S = 50;
    const numOr = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);

    /** The stage now, from a status answer read at readAtMs: {words, elapsedS (at the
        reading), expectedS, vial, line, at, ageS} or null (nothing to say). run = the
        hub's run in flight ({vial, label}), for the vial when the status names none. */
    function liveStage(status, readAtMs, run) {
        const st = status && typeof status === 'object' ? status : null;
        if (!st) return null;
        const block = st.block && typeof st.block === 'object' ? st.block : {};
        const pick = (k) => (st[STAGE_FIELDS[k]] !== undefined && st[STAGE_FIELDS[k]] !== null ? st[STAGE_FIELDS[k]] : block[STAGE_FIELDS[k]]);
        const raw = pick('stage');
        let words = typeof raw === 'string' ? (STAGE_WORDS[raw] || STAGE_WORDS[raw.toLowerCase()] || null) : null;
        let elapsedS = null;
        const runMin = numOr(pick('runMin'));
        if (words) elapsedS = runMin !== null ? runMin * 60 : numOr(st.time_in_state_s);
        else {
            words = typeof st.state === 'string' ? (STAGE_WORDS[st.state] || null) : null;
            elapsedS = numOr(st.time_in_state_s);
        }
        if (!words || st.live === false) return null;
        const exp = numOr(pick('expectedMin'));
        const v = pick('vial');
        const line = pick('line');
        return { words, elapsedS, expectedS: exp !== null && exp > 0 ? exp * 60 : null,
                 vial: Number.isInteger(v) ? v : (run && Number.isInteger(run.vial) ? run.vial : null),
                 label: run && run.label ? run.label : null, line: typeof line === 'string' ? line.slice(0, 200) : null,
                 at: typeof readAtMs === 'number' ? readAtMs : Date.now(), ageS: numOr(st.age_s) || 0 };
    }

    /** "6:18", "1:02:05". */
    function clockSecs(sec) {
        const s = Math.max(0, Math.floor(sec));
        const h = Math.floor(s / 3600);
        const m = Math.floor((s % 3600) / 60);
        const ss = String(s % 60).padStart(2, '0');
        return h ? h + ':' + String(m).padStart(2, '0') + ':' + ss : m + ':' + ss;
    }

    /** The stage's line at nowMs (the timer ticks in the browser from the reading):
        {text: "Data capture · 6:18 of about 11:36 · vial 1 (Blank)", timer, fraction
        (0..1 of "about N", or null), stale (the reading is over 10 s old), words}. */
    function stageView(stage, nowMs) {
        if (!stage) return null;
        const since = Math.max(0, ((typeof nowMs === 'number' ? nowMs : Date.now()) - stage.at) / 1000);
        const timed = TIMED.includes(stage.words) && stage.elapsedS !== null;
        const elapsed = timed ? stage.elapsedS + since : null;
        const parts = [stage.words];
        if (timed) parts.push(clockSecs(elapsed) + (stage.expectedS ? ' of about ' + clockSecs(stage.expectedS) : ''));
        if (stage.vial !== null && stage.words !== 'Ready') parts.push('vial ' + stage.vial + (stage.label ? ' (' + stage.label + ')' : ''));
        const age = stage.ageS + since;
        const stale = age > STALE_S;
        if (stale) parts.push('as of ' + Math.round(age) + ' s ago');
        return { text: parts.join(' · '), words: stage.words, timer: timed ? clockSecs(elapsed) : null, stale,
                 fraction: timed && stage.expectedS ? Math.max(0, Math.min(1, elapsed / stage.expectedS)) : null };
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

    const api = { VIEW, R_OUT, R_IN, RINGS, R_LABEL, R_INJECTOR, HOME, PER_SPOKE, STALE_S, STATE_CUES, markPath,
                  geometry, turnFor, nearestTurn,
                  currentVial, runLabel, vialRuns, vialText, tracker, fromTray, stepVial, nearestVial,
                  STAGE_FIELDS, liveStage, stageView, clockSecs };
    root.GCTrayLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
