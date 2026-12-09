// v10.2 (Ryan: "just make the sampler vials green and red, the icons are way too small and
// it reads poorly"; "use design rules so it doesn't look so bunched up"; "injecting 40
// doesn't look centered and a little too tight"): bigger vials coloured by outcome, one
// spacing rhythm, the labels clear of the rim, the middle optically centred. The alignment
// itself is v10.1.0's (tray_alignment.test.js).
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
global.GCRunView = require('../../static/js/run_view.js');
const T = require('../../static/js/tray_logic.js');

const near = (a, b, tol) => Math.abs(a - b) <= tol;
const OLD = { view: 240, r: 4.3 };            // v10.1.0's drawing

module.exports = (t) => {
    const g = T.geometry(100);
    const r = g.vialR;
    // ── bigger vials: a larger share of the drawing (and every page draws the tray larger) ──
    t.eq(r / g.view >= 1.3 * OLD.r / OLD.view, true);
    t.eq(r >= 1.5 * OLD.r, true);
    // ── one rhythm: the gap between two vials of a spoke = the gap across the inner ring ──
    const radial = g.rings.slice(1).map((x, i) => x - g.rings[i]);
    t.eq(radial.every(d => near(d, radial[0], 0.01)), true);              // rings evenly spaced
    const gapSpoke = radial[0] - 2 * r;
    const gapInner = 2 * g.rings[0] * Math.sin(g.step / 2 * Math.PI / 180) - 2 * r;
    t.eq(gapSpoke >= 0.35 * r && gapInner >= 0.35 * r, true);
    t.eq(Math.abs(gapSpoke - gapInner) <= 0.15 * Math.max(gapSpoke, gapInner), true);
    // the same margin from the inner vials to the hole as from the outer vials to the rim
    const toHole = g.rings[0] - r - g.rIn;
    const toRim = g.rOut - g.rings[4] - r;
    t.eq(toHole >= 3 && near(toHole, toRim, 0.6), true);
    // the injecting vial (larger) still clears the hole and the rim
    t.eq(g.rings[0] - g.runR - g.rIn > 0 && g.rOut - g.rings[4] - g.runR > 0, true);
    // the every-5 numbers clearly outside the rim, inside the drawing
    for (const l of g.labels) {
        const d = Math.hypot(l.x, l.y);
        t.eq([l.text, d - g.labelSize * 0.5 >= g.rOut + 3], [l.text, true]);
        // inside the drawing whatever the turn (100, the one 3-digit number, a little past its edge)
        const half = d + T.textWidth(l.text, g.labelSize) / 2;
        t.eq([l.text, half <= g.view / 2 + (l.text.length > 2 ? 9 : 2)], [l.text, true]);
    }
    // a 150-vial tray still never touches
    const g150 = T.geometry(150);
    t.eq(2 * g150.rings[0] * Math.sin(g150.step / 2 * Math.PI / 180) - 2 * g150.vialR >= 0.35 * g150.vialR, true);

    // ── colour by outcome, never colour alone ──
    const C = T.STATE_CUES;
    t.eq(['done', 'qc-fail', 'problem', 'before-fail', 'running', 'waiting'].map(s => C[s].fill), Array(6).fill('solid'));
    t.eq([C.empty.fill, C.empty.ring], ['none', 'thin']);
    t.eq([C.done.tone, C['qc-fail'].tone, C.problem.tone, C['before-fail'].tone, C.running.tone, C.waiting.tone,
          C['qc-only-wait'].tone, C.empty.tone], ['good', 'bad', 'bad', 'bad', 'accent', 'neutral', 'warn', 'none']);
    // the three reds each keep their own mark
    t.eq([C['qc-fail'].mark, C.problem.mark, C['before-fail'].mark], ['cross', 'bang', 'query']);
    t.eq([C.done.mark, C['qc-only-wait'].mark, C.running.mark, C.waiting.mark], ['check', 'pause', 'none', 'none']);
    // every mark is drawn, inside its vial
    for (const m of ['check', 'cross', 'bang', 'query', 'pause']) {
        const d = T.markPath(m, 10, -20, r);
        t.eq([m, d.length > 0], [m, true]);
        // its absolute points (M, L, Q, C; a dot's arcs are relative) within the vial
        const abs = d.split(/(?=[MLQCa])/).filter(c => /^[MLQC]/.test(c)).flatMap(c => {
            const n = c.slice(1).trim().split(/[\s,]+/).map(Number);
            const out = [];
            for (let i = 0; i + 1 < n.length; i += 2) out.push([n[i], n[i + 1]]);
            return out;
        });
        t.eq([m, abs.length > 1], [m, true]);
        t.eq([m, abs.every(([x, y]) => Math.hypot(x - 10, y + 20) <= 0.8 * r)], [m, true]);
    }
    t.eq(T.markPath('none', 0, 0, r), '');
    // Blank, the QC sample and CAL: a letter while nothing else marks the vial
    t.eq([T.vialLetter('waiting', 'blank'), T.vialLetter('waiting', 'qc'), T.vialLetter('waiting', 'cal'),
          T.vialLetter('running', 'qc'), T.vialLetter('waiting', 'sample'), T.vialLetter('done', 'qc'),
          T.vialLetter('qc-fail', 'qc'), T.vialLetter('empty', null), T.vialLetter('qc', 'qc'), T.vialLetter('loaded', null)],
         ['B', 'Q', 'C', 'Q', '', '', '', '', 'Q', '']);

    // ── the middle: optically centred in the hole, with room, for 1-, 2- and 3-digit vials ──
    const CAPH = T.CAP_HEIGHT;
    const hole = g.rIn;
    const cases = [['Injecting', '1', ''], ['Injecting', '40', ''], ['Injecting', '100', ''], ['Capture', '40', '6:18'],
                   ['Capture', '100', '12:34'], ['Vials', '100', ''], ['Vial', '7', ''], ['Getting ready', '100', '12:34'],
                   ['Post-run', '9', '0:42'], ['Not ready', '40', '']];
    for (const [cap, num, time] of cases) {
        const words = { cap, num, time };
        const m = T.middleLayout(words, hole);
        const keys = ['cap', 'num', 'time'].filter(k => words[k]);
        t.eq(Object.keys(m).filter(k => m[k]).sort(), keys.slice().sort());
        // the group's visual box (each line's cap height above its baseline) is centred on 0
        const top = m[keys[0]].y - CAPH * m[keys[0]].size;
        const bottom = m[keys[keys.length - 1]].y;
        t.eq([cap, num, time, near(top + bottom, 0, 0.5)], [cap, num, time, true]);
        // room above and below the group: at least a fifth of the hole's height
        t.eq([cap, num, -top >= 0, hole - Math.max(-top, bottom) >= 0.2 * hole], [cap, num, true, true]);
        // the gaps between the lines are the same, and at least half the small text's cap height
        const gaps = keys.slice(1).map((k, i) => (m[k].y - CAPH * m[k].size) - m[keys[i]].y);
        t.eq(gaps.every(x => near(x, gaps[0], 0.01) && x >= 0.5 * CAPH * m.cap.size), true);
        // every line fits its chord of the hole with padding (shrunk if it must)
        for (const k of keys) {
            const w = T.textWidth(words[k], m[k].size);
            t.eq([k, words[k], w <= m[k].max + 0.01], [k, words[k], true]);
            const y0 = m[k].y - CAPH * m[k].size;
            const y1 = m[k].y;
            const chord = 2 * Math.sqrt(hole * hole - Math.max(y0 * y0, y1 * y1));
            t.eq([k, m[k].max <= chord - 2 * T.MIDDLE.pad + 0.01], [k, true]);
        }
        // the number leads: at least twice the label's size, never shrunk for 1-3 digits
        t.eq([num, m.num.size >= 2 * m.cap.size, m.num.size === T.MIDDLE.num], [num, true, true]);
    }
    // the number sits on the same baseline whatever its digits (it never jumps 9 -> 10 -> 100)
    const y1 = T.middleLayout({ cap: 'Injecting', num: '1' }, hole).num.y;
    t.eq([T.middleLayout({ cap: 'Injecting', num: '40' }, hole).num.y, T.middleLayout({ cap: 'Injecting', num: '100' }, hole).num.y], [y1, y1]);
    // a long word is made smaller to fit, never cut
    const long = T.middleLayout({ cap: 'Getting ready', num: '100', time: '12:34' }, hole);
    t.eq(long.cap.size < T.MIDDLE.cap && T.textWidth('Getting ready', long.cap.size) <= long.cap.max + 0.01, true);
    t.eq(T.middleLayout({}, hole), { cap: null, num: null, time: null });
    // widths: tabular digits are one width
    t.eq(T.textWidth('100', 10), T.textWidth('888', 10));
    t.eq(T.textWidth('', 10), 0);

    // ── Run page timeline block meta: length + start time, never truncated ──
    const t0 = Date.parse('2026-12-07T13:05:00');
    const t1 = t0 + 18 * 60000;
    t.eq(T.timelineBlockMeta({ state: 'done', start: t0, end: t1 }, 18), '18 min · ' + SL.clock12(t0));
    t.eq(T.timelineBlockMeta({ state: 'running', start: t0, end: t1 }, 18), '~18 min · ' + SL.clock12(t0));
    t.eq(T.timelineBlockMeta({ state: 'waiting', start: t0, end: t1 }, 18), '~18 min · ' + SL.clock12(t0));
    t.eq(T.timelineBlockMeta({ state: 'held', start: null, end: null }, 20), '~20 min');
    t.eq(T.timelineBlockMeta({ state: 'skipped', start: null, end: null }, 18), '');
    t.eq(T.timelineBlockMeta(null, 18), '');
};
