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

    // the drawing, in SVG user units (viewBox -150 -150 300 300, the tray's middle at 0,0).
    // v10.2 (Ryan: "the icons are way too small"; "doesn't look so bunched up"): bigger vials
    // on one spacing rhythm: the gap between two vials of a spoke is the gap across the inner
    // ring, and the inner vials sit as far from the hole as the outer ones from the rim. Only
    // radii changed: every angle, spoke and the turn are v10.1.0's (tray_alignment.test.js).
    const VIEW = 300;
    const VIAL_R = 7;                     // a vial (v10.1.0: 4.3 in a 240 drawing)
    const RUN_R = 8;                      // the vial injecting, a little larger
    const RINGS = [54, 71, 88, 105, 122]; // a spoke's 5 positions, vial 1 of the spoke innermost
    const R_IN = 43;                      // the hole in the middle: 4 clear of the inner vials
    const R_OUT = 133;                    // the tray's rim: 4 clear of the outer vials
    const LABEL_SIZE = 11.5;              // the every-5 numbers' size
    const LABEL_GAP = 4.5;                // from the rim to a number's nearest edge
    const R_INJECTOR = 35;                // the fixed injector mark, in the hole by its edge
    const PER_SPOKE = 5;
    const HOME = 234;                     // vial 1's spoke, degrees anticlockwise from 3 o'clock (ChemStation)
    const LINE_EVERY = 5;                 // spokes between the light lines (every 25 vials)

    const round2 = (v) => Math.round(v * 100) / 100;
    function at(r, deg) {
        const a = deg * Math.PI / 180;
        return { x: round2(r * Math.cos(a)), y: round2(-r * Math.sin(a)) };   // SVG's y runs down
    }

    // The system fonts' shapes, near enough to lay text out without a browser: the cap height
    // (digits are as tall) and each character's advance in em (digits tabular).
    const CAP_HEIGHT = 0.7;
    function charEm(c) {
        if (/[0-9]/.test(c)) return 0.6;
        if (c === ' ') return 0.28;
        if (c === ':' || c === '.' || c === ',' || c === '-' || c === '·') return 0.32;
        if (/[A-Z]/.test(c)) return c === 'I' ? 0.3 : (c === 'M' || c === 'W' ? 0.86 : 0.68);
        if (c === 'i' || c === 'l' || c === 'j') return 0.26;
        if (c === 'm' || c === 'w') return 0.84;
        return 0.55;
    }
    /** About how wide `text` is at `size` (user units). */
    function textWidth(text, size) {
        let em = 0;
        for (const c of String(text || '')) em += charEm(c);
        return round2(em * size);
    }

    /** A number's distance from the middle: its nearest edge LABEL_GAP outside the rim, as
        wide as two digits at least (so 5 ... 95 sit on one circle; 100 a little further). */
    function labelRadius(text) {
        const w = Math.max(textWidth(text, LABEL_SIZE), textWidth('00', LABEL_SIZE));
        return round2(R_OUT + LABEL_GAP + Math.max(w / 2, CAP_HEIGHT * LABEL_SIZE / 2));
    }

    /** Where everything sits for a tray of `size` vials (1..150). */
    function geometry(size) {
        const n = Number.isInteger(size) && size > 0 ? size : 100;
        const spokes = Math.ceil(n / PER_SPOKE);
        const step = 360 / spokes;
        const gap = 2 * RINGS[0] * Math.sin(step / 2 * Math.PI / 180);   // the closest two vials, centre to centre
        const r = round2(Math.min(VIAL_R, gap / 2.4));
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
            const text = String(last);
            labels.push(Object.assign({ text, vial: last, spoke: s }, at(labelRadius(text), HOME + s * step)));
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
        return { size: n, spokes, step, vialR: r, runR: round2(r * RUN_R / VIAL_R), view: VIEW, rOut: R_OUT, rIn: R_IN,
                 rings: RINGS.slice(), labelSize: LABEL_SIZE,
                 vials, labels, lines, injector: Object.assign({ angle: HOME }, at(R_INJECTOR, HOME)) };
    }

    // ── the middle (v10.2: "injecting 40 doesn't look centered and a little too tight") ──
    // Its lines (a word, the number, the run's timer) as one group, optically centred in the
    // hole: each line's cap height above its baseline, one gap between lines, and every line
    // within its chord of the hole with padding (a long word is made smaller, never cut).
    const MIDDLE = { cap: 12, num: 30, time: 12, gap: 6, pad: 6 };
    /** {cap, num, time}: each {y (its baseline), size, max (its width at most)} or null.
        words = {cap, num, time} (strings; empty = no line); hole = the hole's radius;
        measure(text, size) = a line's width (the browser's own, else textWidth). */
    function middleLayout(words, hole, measure) {
        const w = words || {};
        const width = typeof measure === 'function' ? measure : textWidth;
        const R = typeof hole === 'number' && hole > 0 ? hole : R_IN;
        const keys = ['cap', 'num', 'time'].filter(k => w[k] !== undefined && w[k] !== null && String(w[k]) !== '');
        const out = { cap: null, num: null, time: null };
        if (!keys.length) return out;
        const chord = (y0, y1) => {
            const y = Math.max(Math.abs(y0), Math.abs(y1));
            return y >= R ? 0 : 2 * Math.sqrt(R * R - y * y) - 2 * MIDDLE.pad;
        };
        // two passes: lay out at the full sizes, shrink a line that would not fit, lay out again
        const size = {};
        for (const k of keys) size[k] = MIDDLE[k];
        let lay = null;
        for (let pass = 0; pass < 3; pass++) {
            const h = keys.reduce((a, k) => a + CAP_HEIGHT * size[k], 0) + MIDDLE.gap * (keys.length - 1);
            let y = -h / 2;
            lay = {};
            let again = false;
            for (const k of keys) {
                const top = y;
                y += CAP_HEIGHT * size[k];
                const max = round2(chord(top, y));
                lay[k] = { y: round2(y), size: round2(size[k]), max };
                y += MIDDLE.gap;
                const tw = width(String(w[k]), size[k]);
                if (tw > max + 0.01) { size[k] = Math.max(6, size[k] * max / tw * 0.98); again = true; }
            }
            if (!again) break;
        }
        return Object.assign(out, lay);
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
        qcOnly}. opts.pcSequence / opts.pcRun / opts.csRunning: ChemStation is actively running (v10.2/v10.3.2). */
    function tracker(t, nowMs, opts) {
        const pc = !!(opts && opts.pcSequence);
        const pcRun = !pc && opts && opts.pcRun === 'run';
        const csRun = !pc && !pcRun && !!(opts && opts.csRunning);
        const tag = pc ? 'sequence running at GC' : (pcRun ? 'run running at GC' : (csRun ? 'ChemStation running' : null));
        const pcParts = tag ? [tag] : [];
        const v = t && t.view;
        const seq = v && v.sequence;
        if (!seq || !t.kind) {
            return tag ? { text: 'No hub sequence · ' + tag, tone: 'run' }
                       : { text: 'No sequence', tone: 'idle' };
        }
        const runs = live(v.runs);
        const loaded = new Set(runs.filter(r => Number.isInteger(r.vial)).map(r => r.vial)).size;
        if (t.kind === 'draft' || seq.state === 'draft') {
            return { text: ['Idle', plural(loaded, 'vial') + ' loaded'].concat(pcParts).join(' · '), tone: tag ? 'run' : 'idle' };
        }
        if (seq.state === 'starting') {
            return { text: ['Starting', plural(loaded, 'vial') + ' loaded'].concat(pcParts).join(' · '), tone: 'held' };
        }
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
        if (seq.state === 'paused') return { text: ['Paused'].concat(counts, pcParts).join(' · '), tone: 'held' };
        if (t.qcOnly) return { text: ['QC only · samples wait'].concat(counts, pcParts).join(' · '), tone: 'held' };
        const reason = v.gate && v.gate.reason;
        if (reason && reason !== 'go' && reason !== 'run-in-progress' && RV.HOLD_WORDS[reason]) {
            return { text: [capital(RV.HOLD_WORDS[reason])].concat(counts, ends ? [ends] : [], pcParts).join(' · '), tone: 'held' };
        }
        return { text: ['Between runs'].concat(counts, ends ? [ends] : [], pcParts).join(' · '), tone: 'run' };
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

    /** v10.4.1: which portion of the run ChemStation is in (for the middle progress circle), or null when idle. */
    function stagePhase(stage) {
        if (typeof stage !== 'string' || !stage || stage === 'Ready') return null;
        if (stage === 'Data capture') return 'capture';
        if (stage.startsWith('Post-run')) return 'postrun';
        if (stage === 'Injecting') return 'injecting';
        if (stage === 'Getting ready (GC not ready yet)' || stage === 'Waiting for the GC to be ready') return 'notready';
        return null;
    }

    /** {words, short, vial, timer, fraction} for the tray, or null without a stage. */
    function runProgress(cs, nowMs) {
        const b = cs && cs.block;
        const stage = b && b[STAGE_FIELDS.stage];
        if (typeof stage !== 'string' || !stage) return null;
        const phase = stagePhase(stage);
        let el = RV.runElapsedS(cs, nowMs);
        if (el === null && phase !== null && typeof RV.stageElapsedS === 'function') {
            el = RV.stageElapsedS(cs, nowMs);
        }
        const exp = phase !== null && typeof RV.stageExpectedMin === 'function'
            ? RV.stageExpectedMin(cs)
            : b[STAGE_FIELDS.expectedMin];
        const v = b[STAGE_FIELDS.vial];
        return { words: stage, short: SHORT_WORDS[stage] || null, vial: Number.isInteger(v) ? v : null,
                 timer: el !== null ? mmss(el) : null,
                 fraction: el !== null && typeof exp === 'number' && exp > 0 ? Math.max(0, Math.min(1, el / (exp * 60))) : null };
    }

    /** The cards' (and the GC page's) stage line from /api/live's ChemStation summary:
        {text, fraction, onVial} or null. o = {summary, agentLive, name,
        summarySeenAt, nowMs, view, current}. While the GC's agent isn't live, "<GC>'s
        computer isn't reporting." (no stage, timer, ring or bar): its last status would read
        as fresh. A status is aged by the hub's run_status.age_s (its age on the GC's own clock
        plus the hub's since) and this browser's time since it read it (read_at): never a clock
        against another. */
    function cardStage(o) {
        const s = (o && o.summary) || {};
        const onSeq = s.sequence_id !== null && s.sequence_id !== undefined;
        const start = onSeq ? RV.stageView(s.start_stage, o.nowMs, o.summarySeenAt) : null;
        const pcKind = s.pc_run === 'sequence' || s.pc_run === 'run' ? s.pc_run : null;
        const hasRun = !!(s.run_status && s.run_status.stage);
        const csActive = !!(pcKind || s.sequence_on === 1 || ['RUN', 'POSTRUN', 'INJECTING'].includes(s.state));
        // Don't let an old refusal (step 0) hide live ChemStation run progress
        const starting = !!(start && start.step !== 5 && !(start.step === 0 && csActive));
        if (!starting && !hasRun && !pcKind) return null;
        if (!o.agentLive) return { text: (o.name || 'The GC') + "'s computer isn't reporting.", fraction: null, onVial: null };
        if (starting) return { text: start.text + (start.slow ? ' · ' + start.slow : ''), fraction: null, onVial: null };
        const rs = s.run_status || {};
        const extra = { acq_status: s.state || null, acq_status_since: s.since || null };
        const cs = { live: true,
                     block: pcKind ? Object.assign({}, extra, rs, { pc_run: s.pc_run, pc_data_file: s.pc_data_file || null })
                                   : Object.assign({}, extra, rs),
                     readAt: typeof rs.read_at === 'number' ? rs.read_at : o.summarySeenAt,
                     statusAgeS: typeof rs.age_s === 'number' ? rs.age_s : 0 };
        const pr = hasRun ? runProgress(cs, o.nowMs) : null;
        if (pcKind) {
            return { text: RV.pcRunText(cs, o.nowMs), fraction: pr ? pr.fraction : null, onVial: null };
        }
        const text = RV.runStatusText(cs, o.nowMs, vialNamer(o.view));
        const cur = o.current;
        const mine = (cur !== null && cur !== undefined && (pr.vial === null || pr.vial === cur))
            || ((cur === null || cur === undefined) && pr && pr.fraction !== null && stagePhase(pr.words) !== null);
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

    // Each vial state's look beyond its colour (review: never colour alone): the dot's fill
    // (none, a tint, solid), its ring, a mark inside it, its size and its tone (the colour:
    // tray.css). v10.2 (Ryan: "just make the sampler vials green and red"): done is a solid
    // green vial with a check; a failed QC, a run that needs a person and a run before a
    // failed QC are solid red, each with its own mark (a cross, "!", "?"); loaded is a solid
    // neutral; empty a faint outline; injecting the accent, larger, with its ring timer.
    // The builder's loaded/blank/qc/cal are "waiting" (Blank, QC and CAL add their letter);
    // its clash is "problem".
    const WAITING = { fill: 'solid', ring: 'none', mark: 'none', size: 'normal', tone: 'neutral' };
    const PROBLEM = { fill: 'solid', ring: 'none', mark: 'bang', size: 'normal', tone: 'bad' };
    const STATE_CUES = {
        empty: { fill: 'none', ring: 'thin', mark: 'none', size: 'normal', tone: 'none' },
        waiting: WAITING, loaded: WAITING, blank: WAITING, qc: WAITING, cal: WAITING,
        running: { fill: 'solid', ring: 'halo', mark: 'none', size: 'large', tone: 'accent' },
        done: { fill: 'solid', ring: 'none', mark: 'check', size: 'normal', tone: 'good' },
        'before-fail': { fill: 'solid', ring: 'none', mark: 'query', size: 'normal', tone: 'bad' },
        'qc-fail': { fill: 'solid', ring: 'none', mark: 'cross', size: 'normal', tone: 'bad' },
        'qc-only-wait': { fill: 'tint', ring: 'dashed', mark: 'pause', size: 'normal', tone: 'warn' },
        problem: PROBLEM, clash: PROBLEM,
    };
    // Blank, the QC sample and CAL: a letter in the vial while no state mark is there (a done
    // or failed one shows its check or cross; its tip says what it is)
    const KIND_LETTERS = { blank: 'B', qc: 'Q', cal: 'C' };
    /** The letter in a vial of `state` holding `kind`, or ''. */
    function vialLetter(state, kind) {
        const cue = STATE_CUES[state];
        if (!cue || state === 'empty' || cue.mark !== 'none') return '';
        return KIND_LETTERS[kind] || KIND_LETTERS[state] || '';
    }
    /** The mark inside a vial at (x, y) as an SVG path, or '' (r = the vial's radius). The
        marks are drawn in a 7-unit vial and scaled. */
    function markPath(mark, x, y, r) {
        const k = (r || VIAL_R) / VIAL_R;
        const p = (dx, dy) => round2(x + dx * k) + ' ' + round2(y + dy * k);
        switch (mark) {
        case 'check': return 'M' + p(-3, 0.2) + 'L' + p(-0.9, 2.4) + 'L' + p(3.1, -2.2);
        case 'cross': return 'M' + p(-2.5, -2.5) + 'L' + p(2.5, 2.5) + 'M' + p(2.5, -2.5) + 'L' + p(-2.5, 2.5);
        case 'bang': return 'M' + p(0, -3.4) + 'L' + p(0, 0.9) + 'M' + p(0, 3.1) + 'L' + p(0, 3.2);
        case 'query': return 'M' + p(-2.1, -1.6) + 'Q' + p(-2, -3.6) + ' ' + p(0, -3.6) + 'Q' + p(2.2, -3.6) + ' ' + p(2.2, -1.6) +
                             'Q' + p(2.2, -0.2) + ' ' + p(0.2, 0.4) + 'L' + p(0, 1.2) + 'M' + p(0, 3.1) + 'L' + p(0, 3.2);
        case 'pause': return 'M' + p(-1.4, -2.4) + 'L' + p(-1.4, 2.4) + 'M' + p(1.4, -2.4) + 'L' + p(1.4, 2.4);
        case 'dot': return 'M' + p(-1.4, 0) + 'a' + round2(1.4 * k) + ' ' + round2(1.4 * k) + ' 0 1 0 ' + round2(2.8 * k) + ' 0' +
                           'a' + round2(1.4 * k) + ' ' + round2(1.4 * k) + ' 0 1 0 ' + round2(-2.8 * k) + ' 0';
        default: return '';
        }
    }

    /** v10.2: the second line inside a Run-page timeline block: its length and start time,
        e.g. "18 min · 1:05 pm" (ended) or "~18 min · 2:00 pm" (running or waiting). */
    function timelineBlockMeta(block, cycleMin) {
        if (!block) return '';
        const hasSpan = typeof block.start === 'number' && typeof block.end === 'number' && block.end > block.start;
        if (block.state === 'skipped' && !hasSpan) {
            return typeof block.start === 'number' && SL ? SL.clock12(block.start) : '';
        }
        const mins = hasSpan ? Math.max(1, Math.round((block.end - block.start) / 60000))
            : (SL ? Math.round(SL.cycleOf(cycleMin)) : 18);
        const approx = block.state === 'waiting' || block.state === 'held' || block.state === 'qc-only-wait' || block.state === 'running';
        const parts = [(approx ? '~' : '') + mins + ' min'];
        if (typeof block.start === 'number' && SL) parts.push(SL.clock12(block.start));
        return parts.join(' · ');
    }

    /** v10.3.2: overlay ChemStation's live active run (and observed seq_runs history) onto
        a tray's cells/current/stage whenever no hub run is in flight, so even a sequence or
        run started directly at ChemStation turns the tray, colours completed vials green,
        lights the active vial, draws its progress ring and ticks the center timer.
        o = { rack, cs, summary, summarySeenAt, agentLive, nowMs, hubInFlight }. */
    function overlayChemstationTray(cells, current, o) {
        const opts = o || {};
        if (opts.hubInFlight || opts.agentLive === false) {
            return { cells: cells || [], current, stage: null, active: false, liveCount: 0 };
        }
        const nowMs = typeof opts.nowMs === 'number' ? opts.nowMs : Date.now();
        let cs = opts.cs || null;
        if (!cs && opts.summary && typeof opts.summary === 'object') {
            const s = opts.summary;
            const rs = s.run_status && typeof s.run_status === 'object' ? s.run_status : {};
            cs = {
                live: true,
                block: Object.assign({
                    bridge: 'ok', service: s.service || 'log',
                    acq_status: s.state || null, acq_status_since: s.since || null, sequence_on: s.sequence_on,
                    pc_run: s.pc_run || null, pc_data_file: s.pc_data_file || null,
                }, rs),
                readAt: typeof rs.read_at === 'number' ? rs.read_at : (opts.summarySeenAt || nowMs),
                statusAgeS: typeof rs.age_s === 'number' ? rs.age_s : 0,
            };
        }
        const ar = cs && RV ? RV.activeChemstationRun(cs, nowMs) : null;
        if (!ar) return { cells: cells || [], current, stage: null, active: false, liveCount: 0 };
        const s = SL.withDefaults(opts.rack);
        const size = s.tray_size;
        const hadCells = Array.isArray(cells) && cells.length > 0;
        const map = new Map();
        if (hadCells) {
            for (const c of cells) map.set(c.vial, Object.assign({}, c));
        } else {
            for (let v = 1; v <= size; v++) {
                map.set(v, { vial: v, state: 'empty', kind: null, text: 'Vial ' + v + ': empty', lines: ['Empty'], href: null });
            }
        }
        const observed = RV ? RV.csObservedRuns(cs, nowMs) : [];
        const seenVials = new Set();
        const nameByVial = new Map();
        if (!hadCells) {
            const byVial = new Map();
            for (const r of observed) {
                if (!Number.isInteger(r.vial) || r.vial < 1 || r.vial > size) continue;
                if (!byVial.has(r.vial)) byVial.set(r.vial, []);
                byVial.get(r.vial).push(r);
            }
            for (const [vial, list] of byVial) {
                seenVials.add(vial);
                const pick = list.find(r => r.state === 'running')
                    || list.find(r => r.state === 'failed')
                    || list.filter(r => r.state === 'ended').pop()
                    || list.find(r => r.state === 'waiting')
                    || list[list.length - 1];
                const st = pick.state === 'running' ? 'running'
                    : (pick.state === 'failed' ? 'problem' : (pick.state === 'waiting' ? 'waiting' : 'done'));
                const kind = pick.kind === 'blank' || pick.kind === 'qc' || pick.kind === 'cal' ? pick.kind : null;
                const label = pick.name || pick.dataFile || ('Vial ' + vial);
                nameByVial.set(vial, label);
                const stateWord = st === 'running' ? 'Running at ChemStation'
                    : (st === 'problem' ? 'Stopped / error' : (st === 'waiting' ? 'Queued at ChemStation' : 'Done'));
                const when = st === 'waiting' && pick.startMs ? ' · starts ~' + SL.clock12(pick.startMs)
                    : (pick.endMs && !pick.estimatedTime ? ' · ended ' + SL.clock12(pick.endMs)
                        : (pick.startMs && st === 'running' ? ' · since ' + SL.clock12(pick.startMs) : ''));
                map.set(vial, {
                    vial, state: st, kind,
                    text: 'Vial ' + vial + ': ' + label + ', ' + stateWord.toLowerCase(),
                    lines: [label, stateWord + when], href: null,
                });
            }
        }
        let nextCurrent = current;
        if (Number.isInteger(ar.vial) && ar.vial >= 1 && ar.vial <= size) {
            seenVials.add(ar.vial);
            nextCurrent = ar.vial;
            const prev = map.get(ar.vial) || { vial: ar.vial, kind: null, href: null };
            const label = nameByVial.get(ar.vial) || ar.dataFile || (prev.lines && prev.lines[0] && prev.lines[0] !== 'Empty' ? prev.lines[0] : 'Vial ' + ar.vial);
            map.set(ar.vial, Object.assign({}, prev, {
                vial: ar.vial, state: 'running',
                text: 'Vial ' + ar.vial + ': ' + label + ', running at ChemStation',
                lines: [label, 'Running at ChemStation'],
            }));
        }
        const pr = runProgress(cs, nowMs);
        const text = RV ? (RV.pcRunText(cs, nowMs) || RV.runStatusText(cs, nowMs)) : null;
        const stage = pr && nextCurrent !== null && (pr.vial === null || pr.vial === nextCurrent)
            ? Object.assign({}, pr, { text: text || pr.words }) : null;
        const outCells = [];
        for (let v = 1; v <= size; v++) {
            const c = map.get(v);
            if (c) outCells.push(c);
        }
        return { cells: outCells, current: nextCurrent, stage, active: true, liveCount: seenVials.size };
    }

    const api = { VIEW, R_OUT, R_IN, RINGS, R_INJECTOR, HOME, PER_SPOKE, STATE_CUES, markPath, vialLetter, KIND_LETTERS,
                  CAP_HEIGHT, MIDDLE, textWidth, labelRadius, middleLayout, timelineBlockMeta,
                  geometry, turnFor, nearestTurn,
                  currentVial, runLabel, vialRuns, vialText, tracker, fromTray, stepVial, nearestVial,
                  STAGE_FIELDS, stagePhase, runProgress, vialNamer, cardStage, overlayChemstationTray };
    root.GCTrayLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
