/* drift_chart.js: compact Blank baseline & QC cut trend sparklines.

   Pure logic (node-tested in tests/js/drift_chart.test.js):
     computeSparkline(points, opts) ->
       { width, height, polyline, dots: [{x, y, ok, label, value}],
         baselineY, thresholdY, thresholdLowY, summary }

   DOM renderer:
     render(host, data) renders both compact sparklines side by side (Blank
     baseline + QC cut trend) using createElementNS for SVG and textContent
     only (no HTML sinks), styled exclusively with tokens.css variables.

   Exports: window.GCDriftChart in the browser, module.exports in Node. */
(function (root) {
    'use strict';

    const SVG_NS = 'http://www.w3.org/2000/svg';
    const DEFAULT_WIDTH = 220;
    const DEFAULT_HEIGHT = 56;
    const DEFAULT_PAD_X = 8;
    const DEFAULT_PAD_Y = 8;

    function round2(v) {
        return Math.round(v * 100) / 100;
    }

    function isFiniteNum(v) {
        return typeof v === 'number' && Number.isFinite(v);
    }

    function fmtNum(v) {
        if (!isFiniteNum(v)) return '0';
        const r = Math.round(v * 10) / 10;
        return Number.isInteger(r) ? String(r) : r.toFixed(1);
    }

    function fmtSignedPct(v) {
        const r = Math.round(v);
        if (r > 0) return '+' + r + '%';
        if (r < 0) return String(r) + '%';
        return '0%';
    }

    function inferKind(list, opts) {
        if (opts && (opts.kind === 'blank' || opts.kind === 'qc')) return opts.kind;
        for (const p of list) {
            if (!p || typeof p !== 'object') continue;
            if (Object.prototype.hasOwnProperty.call(p, 'worst_pct') ||
                Object.prototype.hasOwnProperty.call(p, 'outcome')) return 'qc';
            if (Object.prototype.hasOwnProperty.call(p, 'max_intensity_pa')) return 'blank';
        }
        return 'blank';
    }

    function xForIndex(i, count, width, padX) {
        if (count <= 1) return round2(width / 2);
        const plotW = Math.max(1, width - 2 * padX);
        return round2(padX + (i / (count - 1)) * plotW);
    }

    /** Compute sparkline geometry and summary text for blank or QC trend points. */
    function computeSparkline(points, opts) {
        const o = opts && typeof opts === 'object' ? opts : {};
        const list = Array.isArray(points) ? points : [];
        const kind = inferKind(list, o);
        const width = isFiniteNum(o.width) && o.width > 0 ? o.width : DEFAULT_WIDTH;
        const height = isFiniteNum(o.height) && o.height > 0 ? o.height : DEFAULT_HEIGHT;
        const padX = isFiniteNum(o.padX) && o.padX >= 0 ? o.padX : DEFAULT_PAD_X;
        const padY = isFiniteNum(o.padY) && o.padY >= 0 ? o.padY : DEFAULT_PAD_Y;
        const plotH = Math.max(1, height - 2 * padY);

        if (kind === 'qc') {
            const valid = list.filter(p => p && typeof p === 'object' && isFiniteNum(p.worst_pct));
            const maxAbs = Math.max(100, ...valid.map(p => Math.abs(p.worst_pct))) * 1.15;
            const toY = (val) => round2(padY + (1 - (val + maxAbs) / (2 * maxAbs)) * plotH);
            const baselineY = round2(height / 2);
            const thresholdY = toY(100);
            const thresholdLowY = toY(-100);

            if (!valid.length) {
                return {
                    width, height, polyline: '', dots: [],
                    baselineY, thresholdY, thresholdLowY,
                    summary: 'No recent QCs',
                };
            }

            const dots = valid.map((p, i) => {
                const val = p.worst_pct;
                const outcome = typeof p.outcome === 'string' && p.outcome
                    ? p.outcome
                    : (Math.abs(val) <= 100 ? 'pass' : 'fail');
                const ok = typeof p.outcome === 'string' && p.outcome
                    ? p.outcome.toLowerCase() === 'pass'
                    : (typeof p.ok === 'boolean' ? p.ok : Math.abs(val) <= 100);
                const pctText = fmtSignedPct(val);
                const parts = ['QC ' + pctText + ' of limit'];
                if (typeof p.worst_test === 'string' && p.worst_test) parts.push(p.worst_test);
                parts.push(outcome);
                if (typeof p.injection_dt === 'string' && p.injection_dt) parts.push(p.injection_dt);
                return {
                    x: xForIndex(i, valid.length, width, padX),
                    y: toY(val),
                    ok,
                    label: parts.join(' · '),
                    value: val,
                };
            });

            const last = valid[valid.length - 1];
            const lastDot = dots[dots.length - 1];
            const lastOutcome = typeof last.outcome === 'string' && last.outcome
                ? last.outcome
                : (lastDot.ok ? 'pass' : 'fail');
            const summary = 'Last QC ' + fmtSignedPct(last.worst_pct) + ' of limit (' + lastOutcome + ')';
            const polyline = dots.map(d => d.x + ',' + d.y).join(' ');
            return { width, height, polyline, dots, baselineY, thresholdY, thresholdLowY, summary };
        }

        // Blank baseline sparkline
        const valid = list.filter(p => p && typeof p === 'object' && isFiniteNum(p.max_intensity_pa));
        let threshold = null;
        for (let i = valid.length - 1; i >= 0; i--) {
            if (isFiniteNum(valid[i].threshold_pa) && valid[i].threshold_pa > 0) {
                threshold = valid[i].threshold_pa;
                break;
            }
        }
        if (threshold === null) {
            if (isFiniteNum(o.threshold_pa) && o.threshold_pa > 0) threshold = o.threshold_pa;
            else if (isFiniteNum(o.threshold) && o.threshold > 0) threshold = o.threshold;
        }

        const rawMax = Math.max(threshold || 0, ...valid.map(p => Math.max(0, p.max_intensity_pa)));
        const yMax = rawMax > 0 ? rawMax * 1.15 : 1;
        const toY = (val) => round2(padY + (1 - Math.max(0, val) / yMax) * plotH);
        const baselineY = toY(0);
        const thresholdY = threshold !== null ? toY(threshold) : null;

        if (!valid.length) {
            return {
                width, height, polyline: '', dots: [],
                baselineY, thresholdY, thresholdLowY: null,
                summary: 'No recent blanks',
            };
        }

        const dots = valid.map((p, i) => {
            const val = p.max_intensity_pa;
            const thr = isFiniteNum(p.threshold_pa) && p.threshold_pa > 0 ? p.threshold_pa : threshold;
            const ok = typeof p.ok === 'boolean' ? p.ok : (thr !== null ? val <= thr : true);
            const parts = ['Blank ' + fmtNum(val) + ' pA'];
            if (thr !== null) parts.push('limit ' + fmtNum(thr) + ' pA');
            if (!ok) parts.push('above limit');
            if (typeof p.injection_dt === 'string' && p.injection_dt) parts.push(p.injection_dt);
            return {
                x: xForIndex(i, valid.length, width, padX),
                y: toY(val),
                ok,
                label: parts.join(' · '),
                value: val,
            };
        });

        const last = valid[valid.length - 1];
        const summary = 'Last blank ' + fmtNum(last.max_intensity_pa) + ' pA' +
            (threshold !== null ? ' (limit ' + fmtNum(threshold) + ' pA)' : '');
        const polyline = dots.map(d => d.x + ',' + d.y).join(' ');
        return { width, height, polyline, dots, baselineY, thresholdY, thresholdLowY: null, summary };
    }

    function svgEl(tag, attrs) {
        const el = document.createElementNS(SVG_NS, tag);
        if (attrs) {
            for (const [k, v] of Object.entries(attrs)) {
                if (v === null || v === undefined || v === false) continue;
                el.setAttribute(k, String(v));
            }
        }
        return el;
    }

    function htmlEl(tag, cls, text) {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (text !== undefined && text !== null) el.textContent = String(text);
        return el;
    }

    function buildPanel(title, spec, kind) {
        const panel = htmlEl('div', 'drift-panel drift-' + kind);
        panel.setAttribute('data-testid', 'drift-' + kind);
        panel.style.display = 'grid';
        panel.style.gap = 'var(--s1)';
        panel.style.padding = 'var(--s2) var(--s3)';
        panel.style.border = '1px solid var(--border-light)';
        panel.style.borderRadius = 'var(--radius-md)';
        panel.style.background = 'var(--bg-card)';
        panel.style.minWidth = '0';

        const head = htmlEl('div', 'drift-panel-head');
        head.style.display = 'flex';
        head.style.alignItems = 'baseline';
        head.style.justifyContent = 'space-between';
        head.style.gap = 'var(--s2)';
        head.style.flexWrap = 'wrap';

        const labelEl = htmlEl('span', 'drift-panel-title', title);
        labelEl.style.fontSize = 'var(--fs-sm)';
        labelEl.style.fontWeight = '600';
        labelEl.style.color = 'var(--text)';

        const lastBad = spec.dots.length > 0 && spec.dots[spec.dots.length - 1].ok === false;
        const lastOk = spec.dots.length > 0 && spec.dots[spec.dots.length - 1].ok === true;
        const sumEl = htmlEl('span', 'drift-panel-val' + (lastBad ? ' bad' : (lastOk ? ' ok' : '')), spec.summary);
        sumEl.setAttribute('data-testid', 'drift-' + kind + '-summary');
        sumEl.style.fontSize = 'var(--fs-xs)';
        sumEl.style.color = lastBad ? 'var(--st-error)' : (lastOk ? 'var(--pill-final-fg)' : 'var(--text-muted)');
        sumEl.style.fontVariantNumeric = 'tabular-nums';

        head.appendChild(labelEl);
        head.appendChild(sumEl);

        const ariaLabel = title + ' sparkline: ' + spec.summary;
        const svg = svgEl('svg', {
            class: 'drift-svg',
            viewBox: '0 0 ' + spec.width + ' ' + spec.height,
            role: 'img',
            'aria-label': ariaLabel,
        });
        svg.style.display = 'block';
        svg.style.width = '100%';
        svg.style.height = 'auto';
        svg.style.maxHeight = (spec.height + 12) + 'px';
        svg.style.overflow = 'visible';

        const svgTitle = svgEl('title');
        svgTitle.textContent = ariaLabel;
        svg.appendChild(svgTitle);

        // Baseline (0 pA for blank, 0% center for QC)
        svg.appendChild(svgEl('line', {
            class: 'drift-baseline',
            x1: 4,
            y1: spec.baselineY,
            x2: spec.width - 4,
            y2: spec.baselineY,
            stroke: 'var(--chart-tick)',
            'stroke-width': 1,
        }));

        // Dashed threshold / limit line(s)
        if (spec.thresholdY !== null && spec.thresholdY !== undefined) {
            svg.appendChild(svgEl('line', {
                class: 'drift-limit',
                x1: 4,
                y1: spec.thresholdY,
                x2: spec.width - 4,
                y2: spec.thresholdY,
                stroke: 'var(--warn)',
                'stroke-width': 1,
                'stroke-dasharray': '4 3',
            }));
        }
        if (spec.thresholdLowY !== null && spec.thresholdLowY !== undefined) {
            svg.appendChild(svgEl('line', {
                class: 'drift-limit drift-limit-low',
                x1: 4,
                y1: spec.thresholdLowY,
                x2: spec.width - 4,
                y2: spec.thresholdLowY,
                stroke: 'var(--warn)',
                'stroke-width': 1,
                'stroke-dasharray': '4 3',
            }));
        }

        // Trend polyline
        if (spec.polyline && spec.dots.length > 1) {
            svg.appendChild(svgEl('polyline', {
                class: 'drift-line',
                fill: 'none',
                stroke: 'var(--chart-ink)',
                'stroke-width': 1.5,
                'stroke-linejoin': 'round',
                'stroke-linecap': 'round',
                points: spec.polyline,
            }));
        }

        // Data point dots
        for (const d of spec.dots) {
            const dot = svgEl('circle', {
                class: 'drift-dot ' + (d.ok ? 'ok' : 'bad'),
                cx: d.x,
                cy: d.y,
                r: d.ok ? 3 : 3.5,
                fill: d.ok ? 'var(--good)' : 'var(--bad)',
                stroke: 'var(--bg-card)',
                'stroke-width': 1,
            });
            const tip = svgEl('title');
            tip.textContent = d.label;
            dot.appendChild(tip);
            svg.appendChild(dot);
        }

        panel.appendChild(head);
        panel.appendChild(svg);
        return panel;
    }

    /** Render both Blank baseline and QC cut trend sparklines side by side into host. */
    function render(host, data) {
        if (!host || typeof document === 'undefined') return null;
        const d = data && typeof data === 'object' ? data : {};
        const blanks = Array.isArray(d.blanks) ? d.blanks : [];
        const qcs = Array.isArray(d.qcs) ? d.qcs : (Array.isArray(d.qc) ? d.qc : []);
        const blankSpec = computeSparkline(blanks, {
            kind: 'blank',
            threshold_pa: d.blank_threshold_pa,
        });
        const qcSpec = computeSparkline(qcs, { kind: 'qc' });

        const blankPanel = buildPanel('Blank baseline', blankSpec, 'blank');
        const qcPanel = buildPanel('QC cut trend', qcSpec, 'qc');

        // If host is already a .drift-grid (as on run.html), place both panels directly
        // into its grid; otherwise wrap them in a responsive 2-column grid container.
        const isGrid = !!(host.classList && host.classList.contains('drift-grid')) ||
            (typeof host.className === 'string' && /\bdrift-grid\b/.test(host.className));
        if (isGrid) {
            if (typeof host.replaceChildren === 'function') host.replaceChildren(blankPanel, qcPanel);
            else {
                while (host.firstChild) host.removeChild(host.firstChild);
                host.appendChild(blankPanel);
                host.appendChild(qcPanel);
            }
        } else {
            const wrap = htmlEl('div', 'drift-grid');
            wrap.style.display = 'grid';
            wrap.style.gridTemplateColumns = 'repeat(auto-fit, minmax(220px, 1fr))';
            wrap.style.gap = 'var(--s3)';
            wrap.appendChild(blankPanel);
            wrap.appendChild(qcPanel);
            if (typeof host.replaceChildren === 'function') host.replaceChildren(wrap);
            else {
                while (host.firstChild) host.removeChild(host.firstChild);
                host.appendChild(wrap);
            }
        }
        return { blank: blankSpec, qc: qcSpec };
    }

    const api = { computeSparkline, render, DEFAULT_WIDTH, DEFAULT_HEIGHT };
    root.GCDriftChart = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
