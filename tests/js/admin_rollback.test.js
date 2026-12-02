// static/js/admin_rollback.js, the Roll back DOM glue, in a fake page: a
// stub DOM, a fetch whose server we switch between "v9.0.0 waiting for the
// updater", "down" and "v8.4.0 back up", and timers we run by hand.
//
// The updater kills the hub within about a second of a 202, so the page
// rarely sees the "accepted" answer: a poll that fails (or a 404 from an
// older hub without the route) while a rollback is waiting must go to the
// /healthz watch (then "Back up on v8.4.0" and a reload), never to "Could
// not ask the hub…". If the same process answers again and is no longer
// waiting (refused, no answer), the page shows that instead.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const JS = path.join(__dirname, '..', '..', 'static', 'js');
const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };

function page(server) {
    const els = {};
    const el = (id) => els[id] || (els[id] = {
        id, textContent: '', className: '', hidden: false, disabled: false, value: '', handlers: {},
        addEventListener(ev, fn) { this.handlers[ev] = fn; }, replaceChildren() {}, focus() {},
    });
    const w = { els, reloads: 0, intervals: [], timeouts: new Map(), nextId: 1, posts: [], ready: null };
    const ctx = {
        console, Promise, AbortController, JSON, String, Array, Object,
        setInterval: (fn, ms) => { w.intervals.push({ fn, ms, live: true }); return w.intervals.length; },
        clearInterval: (id) => { if (w.intervals[id - 1]) w.intervals[id - 1].live = false; },
        setTimeout: (fn, ms) => { const id = w.nextId++; w.timeouts.set(id, { fn, ms }); return id; },
        clearTimeout: (id) => { w.timeouts.delete(id); },
        location: { reload() { w.reloads++; } },
        document: { getElementById: el, createElement: () => ({}),
            addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') w.ready = fn; } },
        fetch: async (url) => server.fetch(url),
        GCSession: { readJson: async (r) => ({ status: r.status, body: r.body }) },
        GCShell: { adminPost: async (url, payload) => { w.posts.push({ url, payload }); return server.post(url, payload); } },
    };
    ctx.window = ctx;
    vm.createContext(ctx);
    for (const f of ['restart.js', 'rollback.js', 'admin_rollback.js']) {
        vm.runInContext(fs.readFileSync(path.join(JS, f), 'utf8'), ctx, { filename: f });
    }
    w.msg = () => el('rollback-msg').textContent;
    w.button = () => [el('btn-rollback').textContent, el('btn-rollback').disabled];
    w.load = async () => { el('btn-rollback'); w.ready(); await settle(); };
    w.tick = async (ms = 2000) => {          // every live interval of that period, once
        for (const t of w.intervals.filter((x) => x.live && x.ms === ms)) { await t.fn(); await settle(); }
        await settle();
    };
    w.runTimeouts = async () => {
        for (const [id, t] of Array.from(w.timeouts)) { w.timeouts.delete(id); t.fn(); }
        await settle();
    };
    w.rollBack = async (typed) => {          // open the confirmation, type, press Roll back
        el('btn-rollback').handlers.click();
        el('rollback-typed').value = typed;
        el('rollback-typed').handlers.input();
        await el('btn-rollback-go').handlers.click();
        await settle();
    };
    return w;
}

// A hub whose answers the test changes as the updater would.
function hub() {
    const s = { mode: 'v9', pending: false, outcome: null };
    const state = () => ({ current: 'v9.0.0', target: 'v8.4.0', reason: null, busy: [], blocked: [],
        sequences: [], pending: s.pending, outcome: s.outcome, last_rollback: null, pid: 41 });
    s.fetch = (url) => {
        if (s.mode === 'down') throw new TypeError('Failed to fetch');
        if (url === '/healthz') {
            return s.mode === 'v9' ? { ok: true, status: 200, body: { status: 'ok', pid: 41, version: 'v9.0.0' } }
                : { ok: true, status: 200, body: { status: 'ok', pid: 77, version: 'v8.4.0' } };
        }
        if (url === '/api/admin/hub/rollback') {
            if (s.mode === 'v9') return { ok: true, status: 200, body: state() };
            return { ok: false, status: 404, body: { error: 'not found' } };      // v8.4.0 has no such route
        }
        throw new Error('unexpected ' + url);
    };
    s.post = () => {
        s.pending = true;
        s.mode = 'down';                     // the updater takes it and kills the hub at once
        return { status: 202, body: { state: 'requested', target: 'v8.4.0' } };
    };
    return s;
}

const COULD_NOT = 'Could not ask the hub';

module.exports = async (t) => {
    // ── the 202, then the hub is gone before any poll sees "accepted"
    {
        const s = hub();
        const w = page(s);
        await w.load();
        t.eq(w.button(), ['Roll back to v8.4.0…', false]);
        await w.rollBack('8.4.0');
        t.eq(w.posts.length, 1);
        t.eq(w.msg().includes(COULD_NOT), false);
        t.eq(w.msg(), "The hub stopped answering, as it does while it rolls back to v8.4.0. " +
            'This page reconnects by itself.');
        t.eq(w.button()[1], true);
        await w.tick();                      // still down
        t.eq(w.msg().includes(COULD_NOT), false);
        s.mode = 'v840';                     // back up as v8.4.0 (whose page has no Roll back route)
        await w.tick();
        t.eq(w.msg(), 'Back up on v8.4.0. Reloading…');
        await w.runTimeouts();
        t.eq(w.reloads, 1);
    }

    // ── a poll that fails while the page already knows a rollback is waiting
    {
        const s = hub();
        s.pending = true;
        const w = page(s);
        await w.load();
        t.eq(w.msg().includes('Waiting for its answer'), true);
        s.mode = 'down';
        await w.tick();
        t.eq(w.msg().includes(COULD_NOT), false);
        s.mode = 'v840';
        await w.tick();                      // the GET is a 404 now: still not "Could not ask"
        await w.tick();
        t.eq(w.msg(), 'Back up on v8.4.0. Reloading…');
        await w.runTimeouts();
        t.eq(w.reloads, 1);
    }

    // ── a blip: the same process answers again, and the updater refused
    {
        const s = hub();
        s.pending = true;
        const w = page(s);
        await w.load();
        s.mode = 'down';
        await w.tick();
        s.mode = 'v9';
        s.pending = false;
        s.outcome = { state: 'refused', to: 'v8.4.0', why: 'app is paused' };
        await w.tick();
        t.eq(w.msg(), "The server's updater refused the rollback: app is paused. Nothing changed.");
        t.eq(w.button(), ['Roll back to v8.4.0…', false]);
        t.eq(w.reloads, 0);
    }

    // ── nothing asked: a failed load still says so
    {
        const s = hub();
        s.mode = 'down';
        const w = page(s);
        await w.load();
        t.eq(w.msg().startsWith(COULD_NOT), true);
        t.eq(w.button()[1], true);
    }
};
