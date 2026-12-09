// drift_chart.js: compact blank baseline & QC cut trend sparklines (pure logic + SVG DOM).
const assert = require('assert');
const DC = require('../../static/js/drift_chart.js');

// Minimal DOM stub for testing render(host, data) in Node without jsdom.
function makeFakeDocument() {
    function makeEl(tag, ns) {
        const attrs = {};
        const children = [];
        const style = {};
        const el = {
            tagName: tag,
            namespaceURI: ns || null,
            attrs,
            children,
            style,
            _textContent: '',
            get textContent() {
                if (children.length) return children.map(c => c.textContent).join('');
                return this._textContent;
            },
            set textContent(v) {
                children.length = 0;
                this._textContent = String(v === null || v === undefined ? '' : v);
            },
            get className() { return attrs.class || ''; },
            set className(v) { attrs.class = String(v); },
            setAttribute(k, v) { attrs[k] = String(v); },
            getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
            appendChild(c) { children.push(c); return c; },
            append(...items) { for (const c of items) if (c) children.push(c); },
            replaceChildren(...items) { children.length = 0; for (const c of items) if (c) children.push(c); },
            queryAll(pred) {
                const out = [];
                (function walk(node) {
                    if (pred(node)) out.push(node);
                    for (const ch of node.children || []) walk(ch);
                })(el);
                return out;
            },
        };
        Object.defineProperty(el, 'innerHTML', {
            set() { throw new Error('innerHTML is forbidden in GC Hub'); },
            get() { return ''; },
        });
        return el;
    }
    return {
        createElement(tag) { return makeEl(tag, null); },
        createElementNS(ns, tag) { return makeEl(tag, ns); },
        _makeEl: makeEl,
    };
}

module.exports = (t) => {
    // ── Blank sparkline: empty / invalid inputs ─────────────────────────────
    const emptyBlank = DC.computeSparkline([], { kind: 'blank' });
    t.eq(emptyBlank.dots, []);
    t.eq(emptyBlank.polyline, '');
    t.eq(emptyBlank.summary, 'No recent blanks');
    assert.ok(emptyBlank.width > 0 && emptyBlank.height > 0);
    assert.ok(emptyBlank.baselineY > 0 && emptyBlank.baselineY < emptyBlank.height);
    t.eq(emptyBlank.thresholdY, null);

    const nullBlank = DC.computeSparkline(null, { kind: 'blank', threshold_pa: 10 });
    t.eq(nullBlank.dots, []);
    t.eq(nullBlank.summary, 'No recent blanks');
    assert.ok(typeof nullBlank.thresholdY === 'number' && nullBlank.thresholdY < nullBlank.baselineY);

    // ── Blank sparkline: passing points against threshold_pa ────────────────
    const blanks = [
        { injection_dt: '2026-12-08 08:00:00', max_intensity_pa: 0.8, threshold_pa: 10, ok: true },
        { injection_dt: '2026-12-08 12:00:00', max_intensity_pa: 2.4, threshold_pa: 10, ok: true },
        { injection_dt: '2026-12-09 08:00:00', max_intensity_pa: 1.2, threshold_pa: 10, ok: true },
    ];
    const bs = DC.computeSparkline(blanks, { kind: 'blank', width: 220, height: 56 });
    t.eq(bs.width, 220);
    t.eq(bs.height, 56);
    t.eq(bs.dots.length, 3);
    t.eq(bs.summary, 'Last blank 1.2 pA (limit 10 pA)');
    assert.ok(bs.dots.every(d => d.ok === true));
    // x increases left to right; higher intensity => smaller SVG y
    assert.ok(bs.dots[0].x < bs.dots[1].x && bs.dots[1].x < bs.dots[2].x);
    assert.ok(bs.dots[1].y < bs.dots[2].y && bs.dots[2].y < bs.dots[0].y);
    // threshold line sits above all passing dots; baseline sits below all positive dots
    assert.ok(bs.thresholdY < bs.dots[1].y);
    assert.ok(bs.dots[0].y < bs.baselineY);
    t.eq(bs.polyline.split(' ').length, 3);
    t.eq(bs.dots[2].value, 1.2);
    assert.ok(bs.dots[2].label.includes('1.2 pA'));

    // ── Blank sparkline: excursion above threshold_pa ───────────────────────
    const badBlanks = [
        { injection_dt: '2026-12-08 08:00:00', max_intensity_pa: 1.5, threshold_pa: 10, ok: true },
        { injection_dt: '2026-12-09 08:00:00', max_intensity_pa: 18.4, threshold_pa: 10, ok: false },
    ];
    const bBad = DC.computeSparkline(badBlanks, { kind: 'blank', width: 200, height: 60 });
    t.eq(bBad.dots.map(d => d.ok), [true, false]);
    assert.ok(bBad.dots[1].y >= 0 && bBad.dots[1].y < bBad.thresholdY);
    assert.ok(bBad.thresholdY < bBad.dots[0].y && bBad.dots[0].y < bBad.baselineY);
    t.eq(bBad.summary, 'Last blank 18.4 pA (limit 10 pA)');

    // Single blank point centered horizontally; ok inferred when omitted
    const singleBlank = DC.computeSparkline([{ max_intensity_pa: 12, threshold_pa: 10 }], { kind: 'blank', width: 200, height: 50 });
    t.eq(singleBlank.dots.length, 1);
    t.eq(singleBlank.dots[0].x, 100);
    t.eq(singleBlank.dots[0].ok, false);
    t.eq(singleBlank.summary, 'Last blank 12 pA (limit 10 pA)');

    // ── QC sparkline: empty ─────────────────────────────────────────────────
    const emptyQc = DC.computeSparkline([], { kind: 'qc', width: 220, height: 56 });
    t.eq(emptyQc.dots, []);
    t.eq(emptyQc.polyline, '');
    t.eq(emptyQc.summary, 'No recent QCs');
    t.eq(emptyQc.baselineY, 28);
    assert.ok(typeof emptyQc.thresholdY === 'number' && emptyQc.thresholdY < emptyQc.baselineY);
    assert.ok(typeof emptyQc.thresholdLowY === 'number' && emptyQc.thresholdLowY > emptyQc.baselineY);

    // ── QC sparkline: centered 0%, symmetric ±100% bands ───────────────────
    const qcs = [
        { injection_dt: '2026-12-08 09:00:00', outcome: 'pass', worst_pct: -35, worst_test: '10% Recovery' },
        { injection_dt: '2026-12-08 15:00:00', outcome: 'pass', worst_pct: 0, worst_test: '50% Recovery' },
        { injection_dt: '2026-12-09 09:00:00', outcome: 'pass', worst_pct: 22, worst_test: '90% Recovery' },
    ];
    const qs = DC.computeSparkline(qcs, { kind: 'qc', width: 220, height: 56 });
    t.eq(qs.dots.length, 3);
    t.eq(qs.baselineY, 28);
    t.eq(qs.dots[1].y, 28);
    assert.ok(qs.dots[0].y > qs.baselineY);
    assert.ok(qs.dots[2].y < qs.baselineY);
    // ±100% bands are symmetric about baselineY
    assert.ok(Math.abs((qs.baselineY - qs.thresholdY) - (qs.thresholdLowY - qs.baselineY)) < 0.05);
    assert.ok(qs.thresholdY < qs.dots[2].y);
    assert.ok(qs.dots[0].y < qs.thresholdLowY);
    t.eq(qs.dots.map(d => d.ok), [true, true, true]);
    t.eq(qs.summary, 'Last QC +22% of limit (pass)');
    assert.ok(qs.dots[2].label.includes('+22%'));
    assert.ok(qs.dots[2].label.includes('90% Recovery'));

    // Failing QC beyond +100% scales cleanly and marks ok=false
    const failQcs = [
        { injection_dt: '2026-12-08 09:00:00', outcome: 'pass', worst_pct: -15, worst_test: '50% Recovery' },
        { injection_dt: '2026-12-09 09:00:00', outcome: 'fail', worst_pct: 135, worst_test: 'FBP' },
    ];
    const qFail = DC.computeSparkline(failQcs, { kind: 'qc', width: 220, height: 56 });
    t.eq(qFail.dots.map(d => d.ok), [true, false]);
    assert.ok(qFail.dots[1].y >= 0 && qFail.dots[1].y < qFail.thresholdY);
    t.eq(qFail.summary, 'Last QC +135% of limit (fail)');

    // Negative summary formatting
    const negQc = DC.computeSparkline([{ outcome: 'pass', worst_pct: -18.4, worst_test: 'IBP' }], { kind: 'qc' });
    t.eq(negQc.summary, 'Last QC -18% of limit (pass)');

    // Zero summary formatting
    const zeroQc = DC.computeSparkline([{ outcome: 'pass', worst_pct: 0, worst_test: '50%' }], { kind: 'qc' });
    t.eq(zeroQc.summary, 'Last QC 0% of limit (pass)');

    // Auto-infers kind when opts.kind is omitted
    t.eq(DC.computeSparkline(qcs).summary, 'Last QC +22% of limit (pass)');
    t.eq(DC.computeSparkline(blanks).summary, 'Last blank 1.2 pA (limit 10 pA)');

    // ── DOM render(host, data): SVG via createElementNS + textContent only ──
    const prevDoc = global.document;
    const fakeDoc = makeFakeDocument();
    global.document = fakeDoc;
    try {
        const host = fakeDoc._makeEl('div', null);
        DC.render(host, { blanks, qcs });
        const svgs = host.queryAll(n => n.tagName === 'svg');
        t.eq(svgs.length, 2);
        for (const s of svgs) {
            t.eq(s.namespaceURI, 'http://www.w3.org/2000/svg');
            t.eq(s.getAttribute('role'), 'img');
            assert.ok(s.getAttribute('aria-label') && s.getAttribute('aria-label').length > 5);
        }
        assert.ok(svgs[0].getAttribute('aria-label').includes('Last blank 1.2 pA (limit 10 pA)'));
        assert.ok(svgs[1].getAttribute('aria-label').includes('Last QC +22% of limit (pass)'));
        const circles = host.queryAll(n => n.tagName === 'circle');
        t.eq(circles.length, 6);
        const dashed = host.queryAll(n => n.tagName === 'line' && !!n.getAttribute('stroke-dasharray'));
        // 1 threshold line on blank + 2 limit bands (±100%) on QC = 3 dashed lines
        t.eq(dashed.length, 3);

        // Renders cleanly with empty data too
        DC.render(host, { blanks: [], qcs: [] });
        const emptySvgs = host.queryAll(n => n.tagName === 'svg');
        t.eq(emptySvgs.length, 2);
        assert.ok(emptySvgs[0].getAttribute('aria-label').includes('No recent blanks'));
        assert.ok(emptySvgs[1].getAttribute('aria-label').includes('No recent QCs'));
        t.eq(host.queryAll(n => n.tagName === 'circle').length, 0);

        // .drift-grid host receives two direct .drift-panel children; null readings filtered safely
        const gridHost = fakeDoc._makeEl('div', null);
        gridHost.className = 'drift-grid';
        DC.render(gridHost, {
            blanks: [{ max_intensity_pa: null, threshold_pa: 200, ok: true }, { max_intensity_pa: 3.4, threshold_pa: 200, ok: true }],
            qcs: [{ outcome: 'pass', worst_pct: null, worst_test: null }, { outcome: 'pass', worst_pct: -12.2, worst_test: '50%' }],
        });
        t.eq(gridHost.children.length, 2);
        t.eq(gridHost.queryAll(n => n.tagName === 'circle').length, 2);
    } finally {
        if (prevDoc === undefined) delete global.document;
        else global.document = prevDoc;
    }
};
