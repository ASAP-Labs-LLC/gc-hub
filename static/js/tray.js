/* tray.js (v9.6): the round sampler tray, drawn like ChemStation's tray view
   (GCTrayLogic has the layout and the words), in the hub's own look: one SVG,
   the tokens' colours (tray.css), text only. One component everywhere: the
   Run page's tray, the builder's tray, the Instruments cards and the GC page.

   GCTray.create(host, {label, runHref, compact}) -> {draw(state), highlight(vial), el}
     draw({size, cells: [{vial, state, kind, text, lines, href}], current})
       cells: GCRunView.vialStates' (or the builder's) plus words; `current` is the
       vial at the injector (the tray turns it there, the short way round; on the
       first draw and under prefers-reduced-motion it jumps).
     highlight(vial|null): a run row lights its vial (.hl) and names it in the middle.
   GCTray.cellsFromView(view, rack, {nowMs, qcOnly}) -> {cells, current}: a
     GCRunView.fromSequenceView answer as cells.
   GCTray.swatch(state, kind): a legend's vial.
   GCTray.stageLine() -> {el, show({text, fraction})}: the start's stage or what ChemStation
     is doing now, in GCRunView's words ("Data capture · 6:18 of about 11:36 · vial 1
     (Blank)"), with a thin bar; the tray's setStage shows the same on the vial injecting
     (a ring, the middle's timer).
   GCTray.mount(host, {iid, name}): the compact live sampler (Instruments cards,
     the GC page): GET /api/instruments/<iid>/tray, the tray, the tracker line
     and a way to the Run page; reloads when GCLive names the GC.

   Pointing at a vial (or focusing it) shows its position, who is in it, its
   state and time in a tip and its number in the middle; a click opens its
   sample in Samples (a vial with no sample keeps the tip open); a tap pins the
   tip (with the link); the vials are one tab stop (roving tabindex: arrows,
   PageUp/PageDown by spoke, Home/End; Enter opens the sample; Escape hides). */
(function () {
    'use strict';
    const TL = window.GCTrayLogic;
    const RV = window.GCRunView;
    const NS = 'http://www.w3.org/2000/svg';
    const enc = encodeURIComponent;
    const KINDS = ['blank', 'qc', 'cal'];
    // the GC page's short legend (the Run page has the whole one)
    const SHORT_LEGEND = [['empty', null, 'Empty'], ['waiting', 'sample', 'Loaded'], ['running', 'sample', 'Injecting now'],
                          ['done', 'sample', 'Done'], ['waiting', 'qc', 'QC sample'], ['qc-fail', 'qc', 'Failed QC'],
                          ['problem', 'sample', 'Needs a person']];

    function svg(tag, attrs, ...kids) {
        const el = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(attrs || {})) {
            if (v === null || v === undefined || v === false) continue;
            if (k === 'text') el.textContent = String(v);
            else el.setAttribute(k, v === true ? '' : String(v));
        }
        for (const c of kids) if (c) el.appendChild(c);
        return el;
    }
    function html(tag, props, ...kids) {
        const el = document.createElement(tag);
        for (const [k, v] of Object.entries(props || {})) {
            if (v === null || v === undefined || v === false) continue;
            if (k === 'className') el.className = v;
            else if (k === 'text') el.textContent = String(v);
            else el.setAttribute(k, v === true ? '' : String(v));
        }
        for (const c of kids) if (c) el.appendChild(c);
        return el;
    }
    const reduced = () => !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

    const round2 = (v) => Math.round(v * 100) / 100;
    const KIND_SIZE = 1.25;         // a Blank/QC/CAL letter's size, in vial radii

    function vialClass(kind, extra) {
        return 'vial' + (KINDS.includes(kind) ? ' k-' + kind : '') + (extra || '');
    }

    // the mark inside a vial (review: a state is never told by colour alone)
    function markOf(state) { return (TL.STATE_CUES[state] || TL.STATE_CUES.waiting).mark; }

    /** A legend's vial (the same classes, marks and letters as the tray's). */
    function swatch(state, kind) {
        const mark = markOf(state);
        const r = 7;
        const letter = TL.vialLetter(state, kind || state);
        return svg('svg', { class: 'tray-swatch', viewBox: '-10 -10 20 20', 'aria-hidden': 'true', focusable: 'false' },
            svg('g', { class: vialClass(kind), 'data-state': state, 'data-mark': mark },
                svg('circle', { class: 'v-ring', r: r + 2 }),
                svg('circle', { class: 'v-dot', r }),
                svg('text', { class: 'v-kind', x: 0, y: round2(KIND_SIZE * r * TL.CAP_HEIGHT / 2), 'font-size': round2(KIND_SIZE * r),
                              text: letter }),
                svg('path', { class: 'v-mark', d: TL.markPath(mark, 0, 0, r) })));
    }

    function create(host, opts) {
        const o = opts || {};
        host.classList.add('tray-round');
        if (o.compact) host.classList.add('compact');
        let geom = null;
        let cells = new Map();          // vial -> cell
        let turn = 0;
        let current = null;
        let active = null;              // pointed or focused
        let hl = null;                  // lit by a run row
        let pinned = false;
        let tabVial = 1;
        let drawn = false;
        let els = null;
        let stage = null;               // the run status on the vial injecting: {words, short, timer, fraction, text}, or null

        const root = svg('svg', { class: 'tray-svg', role: 'group', 'aria-label': o.label || 'The tray, vial by vial' });
        const tip = html('div', { className: 'tray-tip', 'data-testid': 'tray-tip', hidden: true });
        host.replaceChildren(root, tip);

        function build(size) {
            geom = TL.geometry(size);
            const h = geom.view / 2;
            root.setAttribute('viewBox', [-h, -h, geom.view, geom.view].join(' '));
            const vials = svg('g', { class: 'tray-vials' });
            const byVial = new Map();
            const r = geom.vialR;
            const kindSize = round2(KIND_SIZE * r);
            for (const p of geom.vials) {
                const g = svg('g', { class: 'vial', 'data-vial': p.vial, 'data-state': 'empty', tabindex: p.vial === 1 ? 0 : -1,
                                     role: 'img', 'aria-label': 'Vial ' + p.vial + ': empty' },
                    svg('circle', { class: 'v-hit', cx: p.x, cy: p.y, r: r + 1.5 }),
                    svg('circle', { class: 'v-ring', cx: p.x, cy: p.y, r: round2(geom.runR + 1.6) }),
                    svg('circle', { class: 'v-dot', cx: p.x, cy: p.y, r }),
                    svg('text', { class: 'v-kind', x: p.x, y: round2(p.y + kindSize * TL.CAP_HEIGHT / 2), 'font-size': kindSize }),
                    svg('path', { class: 'v-mark', d: '' }));
                byVial.set(p.vial, g);
                vials.appendChild(g);
            }
            const cursor = svg('circle', { class: 'tray-cursor', r: round2(r + 2.4), cx: 0, cy: 0, 'aria-hidden': 'true' });
            // the run in flight's timer ("of about N min", the live stage): a ring inside its vial,
            // over a faint track (inside, so it never crowds the vials beside it)
            const ringR = round2(geom.runR * 0.68);
            const track = svg('circle', { class: 'tray-progress-track', r: ringR, cx: 0, cy: 0, 'aria-hidden': 'true' });
            const progress = svg('circle', { class: 'tray-progress', r: ringR, cx: 0, cy: 0, pathLength: 100,
                                             'aria-hidden': 'true' });
            const labelY = round2(geom.labelSize * TL.CAP_HEIGHT / 2);     // a number's middle on its spot
            const turnG = svg('g', { class: 'tray-turn' },
                svg('circle', { class: 'tray-disc', r: geom.rOut }),
                svg('circle', { class: 'tray-hole', r: geom.rIn }),
                ...geom.lines.map(l => svg('line', { class: 'tray-line', x1: l.x1, y1: l.y1, x2: l.x2, y2: l.y2 })),
                vials, track, progress, cursor,
                svg('g', { class: 'tray-nums', 'aria-hidden': 'true' },
                    ...geom.labels.map(l => svg('text', { class: 'tray-num', x: l.x, y: round2(l.y + labelY),
                                                         'font-size': geom.labelSize, text: l.text }))));
            const inj = geom.injector;
            const injector = svg('g', { class: 'tray-injector', 'aria-hidden': 'true' },
                svg('rect', { x: inj.x - 4.5, y: inj.y - 4.5, width: 9, height: 9, rx: 1.8,
                              transform: 'rotate(' + (-inj.angle) + ' ' + inj.x + ' ' + inj.y + ')' }));
            const centerTrack = svg('circle', { class: 'tray-c-track', r: geom.rIn, cx: 0, cy: 0, 'aria-hidden': 'true' });
            const centerProgress = svg('circle', {
                class: 'tray-c-progress', r: geom.rIn, cx: 0, cy: 0, pathLength: 100,
                transform: 'rotate(-90)', 'data-testid': 'tray-center-progress', 'aria-hidden': 'true',
            });
            const capT = svg('text', { class: 'tray-c-cap', x: 0, y: 0 });
            const numT = svg('text', { class: 'tray-c-num', x: 0, y: 0 });
            const timeT = svg('text', { class: 'tray-c-time', x: 0, y: 0, 'data-testid': 'tray-timer' });
            const middle = o.runHref
                ? svg('a', { class: 'tray-center', href: o.runHref, 'data-testid': 'tray-run-link',
                             'aria-label': o.runLabel || 'Open the Run page' },
                      svg('circle', { class: 'tray-c-hit', r: geom.rIn - 4 }), capT, numT, timeT)
                : svg('g', { class: 'tray-center', 'aria-hidden': 'true' }, capT, numT, timeT);
            if (o.runHref) for (const t of [capT, numT, timeT]) t.setAttribute('aria-hidden', 'true');
            root.replaceChildren(svg('title', { text: o.label || 'The tray' }), turnG, injector, centerTrack, centerProgress, middle);
            els = { byVial, cursor, capT, numT, timeT, progress, track, centerTrack, centerProgress, turnG };
            middleKey = '';
            tabVial = 1;
        }

        function cellOf(v) { return cells.get(v) || { vial: v, state: 'empty', kind: null, text: 'Vial ' + v + ': empty', lines: ['Empty'] }; }

        function setTurn(target, animate) {
            turn = TL.nearestTurn(turn, target);
            host.classList.toggle('no-anim', !animate || reduced());
            root.style.setProperty('--turn', turn + 'deg');
            if (!animate) requestAnimationFrame(() => requestAnimationFrame(() => host.classList.remove('no-anim')));
        }

        // v10.2: the middle's lines as one group, optically centred in the hole (GCTrayLogic.middleLayout),
        // each measured by the browser and made smaller only if it would not fit
        let middleKey = '';
        const widthAt10 = new Map();
        function measure(el, text) {
            const key = el.getAttribute('class') + '|' + text;
            if (widthAt10.has(key)) return widthAt10.get(key);
            let w = 0;
            try {
                el.textContent = text;
                el.setAttribute('font-size', 10);
                w = el.getComputedTextLength();
            } catch (e) { w = 0; }
            if (!(w > 0)) return TL.textWidth(text, 10);       // not drawn yet: an estimate (not kept)
            if (widthAt10.size > 200) widthAt10.clear();
            widthAt10.set(key, w);
            return w;
        }
        function setMiddle(cap, num, time) {
            const key = [cap, num, time].join('|');
            if (key === middleKey && els.capT.textContent === cap) return;
            const lines = { cap: els.capT, num: els.numT, time: els.timeT };
            const words = { cap, num, time };
            const w10 = {};
            for (const k of Object.keys(lines)) if (words[k]) w10[words[k]] = measure(lines[k], words[k]);
            const lay = TL.middleLayout(words, geom ? geom.rIn : TL.R_IN, (text, size) => (w10[text] || TL.textWidth(text, 10)) * size / 10);
            for (const k of Object.keys(lines)) {
                const el = lines[k];
                el.textContent = words[k] || '';
                const at = lay[k];
                if (at) { el.setAttribute('y', at.y); el.setAttribute('font-size', at.size); }
            }
            middleKey = key;
        }
        function middleText() {
            const v = active !== null ? active : (hl !== null ? hl : current);
            const isCur = v !== null && v === current;
            let cap;
            let num;
            if (v !== null && geom && v <= geom.size) {
                cap = isCur && active === null && hl === null ? (stage && stage.short ? stage.short : 'Injecting') : 'Vial';
                num = String(v);
            } else if (stage && stage.short && stage.fraction !== null) {
                cap = stage.short;
                num = '';
            } else {
                cap = 'Vials';
                num = geom ? String(geom.size) : '';
            }
            const showTime = (isCur || (v === null && active === null && hl === null)) && stage && stage.timer;
            setMiddle(cap, num, showTime ? stage.timer : '');
        }

        function placeProgress() {
            const hasFrac = !!(geom && stage && stage.fraction !== null && stage.fraction !== undefined);
            const pct = hasFrac ? (Math.max(0, Math.min(1, stage.fraction)) * 100).toFixed(1) : '0.0';
            const phase = stage && TL.stagePhase ? TL.stagePhase(stage.words) : null;
            els.centerTrack.classList.toggle('on', hasFrac);
            els.centerProgress.classList.toggle('on', hasFrac);
            if (hasFrac) {
                els.centerProgress.setAttribute('stroke-dasharray', pct + ' 100');
                if (phase) els.centerProgress.setAttribute('data-phase', phase);
                else els.centerProgress.removeAttribute('data-phase');
            }
            const p = current !== null && hasFrac ? geom.vials[current - 1] : null;
            els.progress.classList.toggle('on', !!p);
            els.track.classList.toggle('on', !!p);
            if (!p) return;
            for (const c of [els.progress, els.track]) { c.setAttribute('cx', p.x); c.setAttribute('cy', p.y); }
            els.progress.setAttribute('stroke-dasharray', pct + ' 100');
            // it starts at 12 o'clock on the screen, however far the tray has turned
            els.progress.setAttribute('transform', 'rotate(' + round2(-90 - turn) + ' ' + p.x + ' ' + p.y + ')');
        }

        function placeCursor() {
            const v = active !== null ? active : hl;
            const p = v !== null && geom ? geom.vials[v - 1] : null;
            els.cursor.classList.toggle('on', !!p);
            if (p) { els.cursor.setAttribute('cx', p.x); els.cursor.setAttribute('cy', p.y); }
            middleText();
        }

        function showTip(v, pin) {
            if (v === null || !geom) { hideTip(); return; }
            const c = cellOf(v);
            pinned = !!pin;
            tip.classList.toggle('pinned', pinned);
            const lines = (c.lines && c.lines.length ? c.lines : [c.text || '']).filter(Boolean)
                .concat(v === current && stage ? [stage.text] : []);
            tip.replaceChildren(html('b', { text: 'Vial ' + v }),
                ...lines.map(l => html('span', { text: l })),
                c.href ? html('a', { className: 'link', href: c.href, 'data-testid': 'tray-tip-link',
                                     tabindex: pinned ? null : '-1', text: 'Open in Samples' }) : null);
            tip.hidden = false;
            const g = els.byVial.get(v);
            const vr = g.querySelector('.v-dot').getBoundingClientRect();
            const hr = host.getBoundingClientRect();
            const tw = tip.offsetWidth;
            const th = tip.offsetHeight;
            const vw = document.documentElement.clientWidth;
            let left = vr.left + vr.width / 2 - tw / 2;
            left = Math.max(8, Math.min(left, vw - tw - 8));
            let top = vr.top - th - 8;
            if (top < 8) top = vr.bottom + 8;
            tip.style.left = Math.round(left - hr.left) + 'px';
            tip.style.top = Math.round(top - hr.top) + 'px';
        }
        function hideTip() {
            pinned = false;
            tip.hidden = true;
            tip.classList.remove('pinned');
        }

        function setActive(v, pin) {
            active = v;
            placeCursor();
            if (v === null) { if (!pinned) hideTip(); return; }
            showTip(v, pin);
        }

        function vialAt(ev) {
            const g = ev.target && ev.target.closest ? ev.target.closest('.vial') : null;
            if (g && root.contains(g)) return +g.dataset.vial;
            // a tap near a vial: the nearest one, in the tray's own (unturned) units
            const m = els.turnG.getScreenCTM();
            if (!m || !geom) return null;
            const pt = root.createSVGPoint();
            pt.x = ev.clientX;
            pt.y = ev.clientY;
            const q = pt.matrixTransform(m.inverse());
            return TL.nearestVial(geom, q.x, q.y);
        }

        function focusVial(v) {
            const old = els.byVial.get(tabVial);
            if (old) old.setAttribute('tabindex', '-1');
            tabVial = v;
            const g = els.byVial.get(v);
            g.setAttribute('tabindex', '0');
            g.focus();
        }

        // how the last press came (a tap pins the tip; a mouse click opens the sample):
        // from pointerdown, since a click's own pointerType is not set everywhere
        let pressedBy = 'mouse';
        root.addEventListener('pointerdown', (ev) => { pressedBy = ev.pointerType || 'mouse'; });
        root.addEventListener('pointerover', (ev) => {
            if (ev.pointerType !== 'mouse' || pinned) return;
            const g = ev.target.closest && ev.target.closest('.vial');
            if (g) setActive(+g.dataset.vial, false);
        });
        root.addEventListener('pointerleave', (ev) => {
            if (ev.pointerType === 'mouse' && !pinned && !root.contains(document.activeElement)) setActive(null);
        });
        root.addEventListener('click', (ev) => {
            if (ev.target.closest && ev.target.closest('.tray-center')) return;          // the Run page link
            const v = vialAt(ev);
            if (v === null) { setActive(null); hideTip(); return; }
            const c = cellOf(v);
            const touch = pressedBy === 'touch' || pressedBy === 'pen';
            pressedBy = 'mouse';
            if (c.href && !touch) { window.location.assign(c.href); return; }
            setActive(v, true);
            const old = els.byVial.get(tabVial);
            if (old) old.setAttribute('tabindex', '-1');
            tabVial = v;
            els.byVial.get(v).setAttribute('tabindex', '0');
        });
        root.addEventListener('focusin', (ev) => {
            const g = ev.target.closest && ev.target.closest('.vial');
            if (g) { tabVial = +g.dataset.vial; setActive(tabVial, pinned && active === tabVial); }
        });
        root.addEventListener('focusout', () => {
            setTimeout(() => {
                if (!host.contains(document.activeElement) && !pinned) setActive(null);
            }, 0);
        });
        root.addEventListener('keydown', (ev) => {
            const g = ev.target.closest && ev.target.closest('.vial');
            if (!g || !geom) return;
            const v = +g.dataset.vial;
            if (ev.key === 'Escape') { if (!tip.hidden) { ev.preventDefault(); ev.stopPropagation(); hideTip(); } return; }
            if (ev.key === 'Enter' || ev.key === ' ') {
                ev.preventDefault();
                const c = cellOf(v);
                if (ev.key === 'Enter' && c.href) window.location.assign(c.href);
                else setActive(v, true);
                return;
            }
            const next = TL.stepVial(v, ev.key, geom.size);
            if (next === null) return;
            ev.preventDefault();
            pinned = false;
            focusVial(next);
        });
        document.addEventListener('pointerdown', (ev) => {
            if (pinned && !host.contains(ev.target)) { hideTip(); setActive(null); }
        }, true);
        document.addEventListener('keydown', (ev) => {
            if (ev.key === 'Escape' && pinned && host.contains(document.activeElement) === false) { hideTip(); setActive(null); }
        });

        function draw(state) {
            const s = state || {};
            const size = Number.isInteger(s.size) && s.size > 0 ? s.size : 100;
            if (!geom || geom.size !== size) { build(size); drawn = false; }
            cells = new Map((s.cells || []).map(c => [c.vial, c]));
            for (const [v, g] of els.byVial) {
                const c = cellOf(v);
                const big = c.state === 'running';        // the vial injecting is a little larger (its timer ring inside)
                g.setAttribute('class', vialClass(c.kind, (hl === v ? ' hl' : '') + (s.current === v ? ' now' : '') + (big ? ' big' : '')));
                g.setAttribute('data-state', c.state);
                const mark = markOf(c.state);
                if (g.getAttribute('data-mark') !== mark) {
                    const p = geom.vials[v - 1];
                    g.setAttribute('data-mark', mark);
                    g.lastChild.setAttribute('d', TL.markPath(mark, p.x, p.y, geom.vialR));
                }
                const dot = g.querySelector('.v-dot');
                const dotR = String(big ? geom.runR : geom.vialR);
                if (dot.getAttribute('r') !== dotR) dot.setAttribute('r', dotR);
                // Blank, the QC sample and CAL: their letter while no state mark is there
                const letter = TL.vialLetter(c.state, c.kind);
                const kt = g.querySelector('.v-kind');
                if (kt.textContent !== letter) kt.textContent = letter;
                const label = (c.text || ('Vial ' + v)) + (v === s.current && s.stage ? '. ' + s.stage.words : '');
                if (g.getAttribute('aria-label') !== label) g.setAttribute('aria-label', label);
                if (c.href) g.setAttribute('data-href', c.href); else g.removeAttribute('data-href');
            }
            current = Number.isInteger(s.current) && s.current <= size ? s.current : null;
            setTurn(current !== null ? TL.turnFor(current, size) : 0, drawn);
            drawn = true;
            setStage(s.stage || null);
        }

        /** The run status on the vial injecting ({words, short, timer, fraction, text}:
            GCTrayLogic.runProgress plus GCRunView's line), or null; cheap enough for a
            one-second tick. */
        function setStage(sv) {
            stage = sv && (current !== null || (sv.fraction !== null && sv.fraction !== undefined)) ? sv : null;
            if (!els) return;
            if (current !== null) {
                // the stage's words only: the timer is shown, never put in a name that would change each second
                const c = cellOf(current);
                const name = (c.text || ('Vial ' + current)) + (stage ? '. ' + stage.words : '');
                const g = els.byVial.get(current);
                if (g.getAttribute('aria-label') !== name) g.setAttribute('aria-label', name);
            }
            placeProgress();
            placeCursor();
            if (!tip.hidden && active !== null) showTip(active, pinned);
        }

        function highlight(vial) {
            const v = Number.isInteger(vial) ? vial : null;
            if (v === hl) return;
            if (hl !== null && els && els.byVial.get(hl)) els.byVial.get(hl).classList.remove('hl');
            hl = v;
            if (hl !== null && els && els.byVial.get(hl)) els.byVial.get(hl).classList.add('hl');
            if (els) placeCursor();
        }

        return { draw, highlight, setStage, el: host, get turn() { return turn; }, get current() { return current; } };
    }

    /** A sequence view (GCRunView.fromSequenceView) as the tray's cells and the vial at the injector. */
    function cellsFromView(view, rack, o) {
        const opts = o || {};
        if (!view) return { cells: [], current: null };
        const nowMs = opts.nowMs !== undefined ? opts.nowMs : Date.now();
        const raw = RV.vialStates(view.runs, rack, { qcOnly: !!opts.qcOnly });
        const det = TL.vialRuns(view, { nowMs, cycleMin: RV.cycleFromEta(view.eta, view.runs, nowMs), qcOnly: !!opts.qcOnly,
                                        onHold: !!(view.eta && view.eta.on_hold) });
        const cells = raw.map(c => {
            const d = det.get(c.vial) || null;
            const words = RV.STATE_WORDS[c.state] || c.state;
            const lines = c.state === 'empty' || !d ? ['Empty'] : [d.label, words.charAt(0).toUpperCase() + words.slice(1) +
                (d.timeText ? ' · ' + d.timeText : ''), d.others ? 'and ' + d.others + ' more run' + (d.others === 1 ? '' : 's') : ''];
            return { vial: c.vial, state: c.state, kind: c.kind, text: TL.vialText(c, d), lines,
                     href: d && d.sampleId !== null ? '/samples/' + enc(d.sampleId) : null };
        });
        const flying = (view.runs || []).find(r => r.state === 'running' || r.state === 'starting') || null;
        return { cells, current: TL.currentVial(view),
                 run: flying ? { vial: Number.isInteger(flying.vial) ? flying.vial : null, label: TL.runLabel(flying) } : null };
    }

    /** The stage line and its thin bar ("of about N min") under a tray. */
    function stageLine() {
        const text = html('span', { className: 'stage-text', 'data-testid': 'tray-stage' });
        const bar = html('span', { className: 'stage-bar', role: 'progressbar', 'aria-label': 'This run, of about its length',
                                   'aria-valuemin': 0, 'aria-valuemax': 100, hidden: true }, html('span', {}));
        const el = html('p', { className: 'tray-stage', hidden: true }, text, bar);
        function show(sv) {
            el.hidden = !sv;
            if (!sv) return;
            text.textContent = sv.text;
            bar.hidden = sv.fraction === null;
            if (sv.fraction !== null) {
                const pct = Math.round(sv.fraction * 100);
                bar.firstChild.style.width = pct + '%';
                bar.setAttribute('aria-valuenow', pct);
            }
        }
        return { el, show };
    }

    /** The compact live sampler: the tray, the tracker line and the Run page link. */
    function mount(host, opts) {
        const o = opts || {};
        const iid = o.iid;
        const runHref = '/instruments/' + enc(iid) + '/run';
        const name = o.name || iid;
        const box = html('div', { className: 'sampler-tray' });
        const line = html('p', { className: 'sampler-line', 'data-testid': 'tray-tracker', 'aria-live': 'polite', text: 'Loading the tray…' });
        const stageL = stageLine();
        const side = html('div', { className: 'sampler-side' }, line, stageL.el);
        if (o.legend) {
            side.appendChild(html('ul', { className: 'legend sampler-legend', 'data-testid': 'tray-legend' },
                ...SHORT_LEGEND.map(([state, kind, label]) => html('li', {}, swatch(state, kind), html('span', { text: label })))));
        }
        host.classList.add('sampler');
        host.replaceChildren(box, side);
        const tray = create(box, { compact: true, runHref, runLabel: 'Open ' + name + "'s Run page",
                                   label: name + "'s sampler tray, vial by vial" });
        let last = null;
        let readAt = Date.now();
        let view = null;
        let current = null;
        // the start's stage and the run status come with /api/live's ChemStation summary
        // (GCLive.chemstation()[iid]: start_stage, sequence_id, run_status with the hub's age_s
        // and this browser's read_at: GCTrayLogic.cardStage ages it by those, one clock each)
        let summary = null;
        let summaryKey = '';
        let summaryAt = Date.now();
        function readSummary() {
            const all = window.GCLive && typeof window.GCLive.chemstation === 'function' ? window.GCLive.chemstation() : null;
            const s = all && all[iid] ? all[iid] : null;
            const rs = s && s.run_status ? Object.assign({}, s.run_status, { age_s: undefined, read_at: undefined }) : null;
            const key = JSON.stringify(s && { st: s.start_stage, rs, seq: s.sequence_id, pc: s.pc_run, pf: s.pc_data_file });
            if (key !== summaryKey) { summaryKey = key; summaryAt = Date.now(); }
            summary = s;                    // the newest age_s and read_at, always
        }
        // v10.1.1: whether GCLive says this GC's agent is live
        function agentLive() {
            const G = window.GCLive;
            if (!G || typeof G.agents !== 'function') return false;
            const a = G.agents().find(x => x.instrument_id === iid);
            return !!a && G.agentLive(a, Date.now());
        }
        function stageNow() {
            return TL.cardStage({ summary, agentLive: agentLive(), name, summarySeenAt: summaryAt,
                                  nowMs: Date.now(), view, current });
        }
        function showTracker(t, nowMs) {
            const live = agentLive();
            const pcSeq = !!(live && summary && summary.pc_run === 'sequence');
            const pcRun = live && summary && summary.pc_run === 'run' ? 'run' : null;
            const csRun = !!(live && summary && (summary.sequence_on === 1 ||
                ['RUN', 'POSTRUN', 'INJECTING'].includes(summary.state)));
            const tr = TL.tracker(t, nowMs, { pcSequence: pcSeq, pcRun, csRunning: csRun });
            if (line.textContent !== tr.text) line.textContent = tr.text;      // aria-live: only real news
            line.dataset.tone = tr.tone;
            host.dataset.state = tr.tone;
        }
        function tickStage() {
            const prevKey = summaryKey;
            readSummary();
            if (summaryKey !== prevKey && last) {
                render();
                return;
            }
            const sv = stageNow();
            stageL.show(sv);
            let vialStage = sv ? sv.onVial : null;
            if (!vialStage && last) {
                const t = TL.fromTray(last, readAt);
                const hubInFlight = !!(t.view && RV.inFlight(t.view.runs));
                const ov = TL.overlayChemstationTray([], current, {
                    rack: t.rack, summary, summarySeenAt: summaryAt,
                    agentLive: agentLive(), nowMs: Date.now(), hubInFlight,
                });
                if (ov.active && ov.stage) vialStage = ov.stage;
            }
            tray.setStage(vialStage);
            if (last) {
                const t = TL.fromTray(last, readAt);
                showTracker(t, Date.now() + (t.view ? t.view.skewMs : 0));
            }
        }
        function render() {
            if (!last) return;
            const t = TL.fromTray(last, readAt);
            const skew = t.view ? t.view.skewMs : 0;
            const nowMs = Date.now() + skew;
            const cv = cellsFromView(t.view, t.rack, { nowMs, qcOnly: t.qcOnly });
            view = t.view;
            readSummary();
            const hubInFlight = !!(t.view && RV.inFlight(t.view.runs));
            const ov = TL.overlayChemstationTray(cv.cells, cv.current, {
                rack: t.rack, summary, summarySeenAt: summaryAt,
                agentLive: agentLive(), nowMs: Date.now(), hubInFlight,
            });
            current = ov.current;
            const sv = stageNow();
            tray.draw({ size: t.rack.tray_size, cells: ov.cells, current,
                        stage: ov.active ? ov.stage : (sv ? sv.onVial : null) });
            showTracker(t, nowMs);
            stageL.show(sv);
        }
        async function load(background) {
            try {
                const r = await window.GCShell.getJSON('/api/instruments/' + enc(iid) + '/tray', background === true);
                if (r.status !== 200 || !r.body) {
                    if (!last) line.textContent = (r.body && r.body.error) || ("The tray couldn't be read (HTTP " + r.status + ').');
                    return;
                }
                last = r.body;
                readAt = Date.now();
                render();
            } catch (e) {
                if (!last) line.textContent = "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').';
            }
        }
        let timer = null;
        function reloadSoon() { clearTimeout(timer); timer = setTimeout(() => load(true), 300); }
        if (window.GCLiveAdapter) {
            window.GCLiveAdapter.subscribe((u) => {
                if (u.reset || (u.instruments || []).includes(iid)) reloadSoon();
                tickStage();                    // the summary may have moved on
            });
        }
        // the tracker's times every 15 s; a reload every 60 s as a safety net (both rest while hidden)
        setInterval(() => { if (!document.hidden) render(); }, 15000);
        setInterval(() => { if (!document.hidden) tickStage(); }, 1000);
        setInterval(() => { if (!document.hidden) load(true); }, 60000);
        load(false);
        const api = { tray, reload: () => load(false), render };
        host.gcTray = api;                     // for the page's tests and a console
        return api;
    }

    window.GCTray = { create, cellsFromView, swatch, mount, stageLine };
})();
