// v10.2: the tray's alignment is v10.1.0's and stays so (Ryan: "that vial tray alignment
// thing was already taken care of in 10.1.0 so no need to touch it outside of the icons").
// tray_alignment.snapshot.json was written from tray_logic.js BEFORE v10.2 touched it: every
// vial's spoke, ring and angle, the every-5 labels' angles, the light lines, the injector's
// angle, HOME and the turn for a few vials. Radii may change (bigger vials need room);
// angles, spokes, the order out from the middle and the turn may not.
const SNAP = require('./tray_alignment.snapshot.json');
const SL = require('../../static/js/sequence_logic.js');
global.GCSequenceLogic = SL;
global.GCRunView = require('../../static/js/run_view.js');
const T = require('../../static/js/tray_logic.js');

// a point's angle in degrees anticlockwise from 3 o'clock (SVG's y runs down), to 0.1°
function deg(p) {
    let a = Math.atan2(-p.y, p.x) * 180 / Math.PI;
    a = ((a % 360) + 360) % 360;
    const r = Math.round(a * 10) / 10;
    return r === 360 ? 0 : r;
}
const dist = (p) => Math.hypot(p.x, p.y);

module.exports = (t) => {
    t.eq([T.HOME, T.PER_SPOKE], [SNAP.HOME, SNAP.PER_SPOKE]);
    for (const [size, want] of Object.entries(SNAP.sizes)) {
        const g = T.geometry(+size);
        t.eq([size, g.spokes, g.step], [size, want.spokes, want.step]);
        // every vial on its v10.1.0 spoke, ring and angle, and drawn at that angle
        t.eq(g.vials.map(v => [v.vial, v.spoke, v.ring, v.angle]), want.vials);
        t.eq(g.vials.map(v => [v.vial, deg(v)]), want.vials.map(w => [w[0], deg({ x: Math.cos(w[3] * Math.PI / 180), y: -Math.sin(w[3] * Math.PI / 180) })]));
        // vial 1 of each spoke innermost: one radius per ring, growing outwards
        const rad = new Map();
        for (const v of g.vials) {
            const d = Math.round(dist(v) * 10) / 10;
            if (rad.has(v.ring)) t.eq([size, v.vial, d], [size, v.vial, rad.get(v.ring)]);
            else rad.set(v.ring, d);
        }
        const rs = [...rad.keys()].sort((a, b) => a - b).map(k => rad.get(k));
        for (let i = 1; i < rs.length; i++) t.eq(rs[i] > rs[i - 1], true);
        // the every-5 numbers at their v10.1.0 angles, outside the rim
        t.eq(g.labels.map(l => [l.text, l.spoke, deg(l)]), want.labels);
        t.eq(g.labels.every(l => dist(l) > g.rOut), true);
        // the light lines every 25 vials, at their angles
        t.eq(g.lines.map(l => deg({ x: l.x2, y: l.y2 })), want.lines);
        // the injector mark at vial 1's spoke, in the hole by its edge
        t.eq([g.injector.angle, deg(g.injector)], want.injector);
        t.eq(dist(g.injector) < g.rIn && dist(g.injector) > g.rIn * 0.6, true);
    }
    // how and when the tray turns: the vial injecting's spoke to the injector, the short way
    for (const [size, turns] of Object.entries(SNAP.turns)) {
        for (const [vial, turn] of Object.entries(turns)) t.eq([size, vial, T.turnFor(+vial, +size)], [size, vial, turn]);
    }
    for (const [prev, target, want] of SNAP.nearest) t.eq([prev, target, T.nearestTurn(prev, target)], [prev, target, want]);
    t.eq([T.turnFor(null, 100), T.turnFor(0, 100)], [0, 0]);
};
