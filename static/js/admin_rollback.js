/* admin_rollback.js (v9.0 lane V, spec D18): Roll back in Admin · Server.
   The words and rules come from rollback.js (GCRollback, node-tested). The
   state is GET /api/admin/hub/rollback (a background GET: never activity),
   read on load, every 30 s, and every 2 s while the updater decides. The
   confirmation is inline (like Restart): what happens, each GC running a
   sequence, any work it would cut short, and the target version typed to
   confirm. Roll back posts through GCShell.adminPost (the page's one
   unlock), forcing only past the busy work the confirmation showed. Once the updater takes it, /healthz is watched until another
   process answers, then the page reloads. Text only. */
(function () {
    'use strict';
    const $ = (id) => document.getElementById(id);
    let state = null;
    let opened = null;          // what the open confirmation showed: {target, busy}
    let fast = null;
    let watching = false;

    function msg(text, kind) {
        const m = $('rollback-msg');
        m.textContent = text || '';
        m.className = 'msg' + (kind ? ' ' + kind : '');
    }
    function items(el, list) {
        el.replaceChildren(...list.map((t) => { const li = document.createElement('li'); li.textContent = t; return li; }));
    }
    async function fetchState() {
        try {
            const r = await fetch('/api/admin/hub/rollback', { cache: 'no-store',
                headers: { Accept: 'application/json', 'X-GC-Background': '1' } });
            const res = await window.GCSession.readJson(r);
            return res.status === 200 ? res.body : null;
        } catch (_e) { return null; }
    }
    async function healthz() {
        const ctl = new AbortController();
        const t = setTimeout(() => ctl.abort(), 3000);
        try {
            const r = await fetch('/healthz', { cache: 'no-store', signal: ctl.signal });
            if (!r.ok) return null;
            const b = (await window.GCSession.readJson(r)).body;
            return b && b.status ? b : null;
        } catch (_e) { return null; } finally { clearTimeout(t); }
    }

    function render() {
        const v = window.GCRollback.view(state);
        const b = $('btn-rollback');
        b.textContent = v.label;
        b.disabled = v.disabled;
        if (v.disabled) { $('rollback-confirm').hidden = true; opened = null; }
        msg(v.note, v.kind);
    }

    async function refresh() {
        if (watching) return;
        const s = await fetchState();
        if (watching) return;
        state = s;
        render();
        const o = s && s.outcome;
        if (o && (o.state === 'accepted' || o.state === 'taken')) { stopFast(); watch(); return; }
        if (s && s.pending) startFast(); else stopFast();
    }
    function startFast() { if (!fast) fast = setInterval(refresh, 2000); }
    function stopFast() { if (fast) { clearInterval(fast); fast = null; } }

    function watch() {
        watching = true;
        const oldPid = state && state.pid;
        const oldVersion = state && state.current;
        const target = state && state.outcome && state.outcome.to;
        let tries = 0;
        const timer = setInterval(async () => {
            tries++;
            const b = await healthz();
            if (window.serverReplaced(oldPid, b, oldVersion)) {
                clearInterval(timer);
                const text = window.GCRollback.backText(oldVersion, target, b.version);
                msg(text, text.startsWith('Back up') ? 'ok' : 'err');
                setTimeout(() => location.reload(), 1500);
            } else if (tries > 150) {
                clearInterval(timer);
                msg('The hub did not come back within 5 minutes. Check the tray on ASAPSV1.', 'err');
            }
        }, 2000);
    }

    function open() {
        if (!state || !state.target) return;
        const c = window.GCRollback.confirmText(state);
        const busy = window.GCRollback.busyPrompt(state);
        opened = { target: state.target, busy };
        $('rollback-text').textContent = c.intro;
        items($('rollback-facts'), c.items);
        $('rollback-busy-text').hidden = !busy;
        $('rollback-busy-text').textContent = busy ? busy.text : '';
        items($('rollback-busy'), busy ? busy.items : []);
        const blocked = !!(busy && !busy.canForce);
        $('rollback-type').hidden = blocked;
        $('rollback-type-label').textContent = c.typeLabel;
        $('rollback-typed').value = '';
        const btn = $('btn-rollback-go');
        btn.hidden = blocked;
        btn.textContent = busy ? 'Roll back anyway' : c.goLabel;
        btn.disabled = true;
        $('rollback-confirm').hidden = false;
        (blocked ? $('btn-rollback-cancel') : $('rollback-typed')).focus();
    }
    function typed() {
        $('btn-rollback-go').disabled = !(opened && window.GCRollback.confirmMatches($('rollback-typed').value, opened.target));
    }

    async function go() {
        const btn = $('btn-rollback-go');
        if (btn.disabled) return;
        // force only for the busy work the person was shown; work that started
        // since is refused by the server and named in the message
        const payload = { confirm: $('rollback-typed').value };
        if (opened && opened.busy && opened.busy.canForce) payload.force = true;
        btn.disabled = true;
        const res = await window.GCShell.adminPost('/api/admin/hub/rollback', payload,
            { reason: 'Roll back the hub', quiet: true });
        if (!res) { typed(); return; }                      // the password prompt was cancelled
        if (res.status !== 202) {
            typed();
            msg((res.body && res.body.error) || 'The rollback was refused.', 'err');
            return;
        }
        $('rollback-confirm').hidden = true;
        opened = null;
        await refresh();
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!$('btn-rollback')) return;
        $('btn-rollback').addEventListener('click', open);
        $('rollback-typed').addEventListener('input', typed);
        $('rollback-typed').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
        $('btn-rollback-go').addEventListener('click', go);
        $('btn-rollback-cancel').addEventListener('click', () => {
            $('rollback-confirm').hidden = true;
            opened = null;
            $('btn-rollback').focus();
        });
        refresh();
        setInterval(() => { if (!fast) refresh(); }, 30000);
    });
})();
