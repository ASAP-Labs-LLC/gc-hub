/* vetting_toggle.js (v9 lane W; spec §23, review fix 2): turning vetting on
   (with a reason) or off for a GC, an admin action (GCShell.adminPost, which
   sends through GCAdminUnlock.sendAdmin). Used by the Vetting page and by the
   GC's own pages: any <button data-vetting-toggle="<iid>" [data-name]> is
   labelled from /api/live's vetting summary (GCLive.vetting()) and shown once
   that summary has arrived. Words: GCVetting.toggleModel; the question:
   GCConfirm (the page includes _confirm_dialog.html). Text only. */
(function (root) {
    'use strict';
    const $ = (id) => document.getElementById(id);

    function summary(iid) {
        const all = root.GCLive && typeof root.GCLive.vetting === 'function' ? root.GCLive.vetting() : {};
        const v = all && all[iid];
        return { on: !!(v && v.on), waiting: v && Number.isInteger(v.waiting) ? v.waiting : 0 };
    }

    /** Ask, then turn vetting on/off for ``g`` ({instrument_id, name, on,
        waiting}); the answer's status ({on, ...}), or null (cancelled/refused). */
    async function ask(g) {
        const V = root.GCVetting;
        const tg = V.toggleModel(g);
        const ans = root.GCConfirm ? await root.GCConfirm.ask({
            title: tg.title, text: tg.text, ok: tg.ok, danger: !tg.on,
            input: tg.input, inputRequired: !!tg.input }) : null;
        if (!ans) return null;
        const r = await root.GCShell.adminPost('/api/admin/instruments/' + encodeURIComponent(g.instrument_id) + '/vetting',
                                               tg.on ? { on: true, reason: ans.input } : { on: false },
                                               { reason: tg.title });
        if (!r || r.status !== 200 || !r.body) return null;
        const name = g.name || g.instrument_id;
        root.GCShell.toast(r.body.status.on ? 'Vetting is on for ' + name + '.' : 'Vetting is off for ' + name + '.');
        if (root.GCLive && root.GCLive.pollNow) root.GCLive.pollNow();
        return r.body.status;
    }

    function label(btn, st) {
        const iid = btn.getAttribute('data-vetting-toggle');
        const s = st || summary(iid);
        btn.textContent = root.GCVetting.toggleModel({ on: s.on, name: iid, waiting: s.waiting }).label;
        btn.dataset.on = s.on ? '1' : '0';
    }

    function mount() {
        const buttons = Array.from(document.querySelectorAll('[data-vetting-toggle]'));
        if (!buttons.length || !root.GCVetting || !root.GCShell) return;
        for (const btn of buttons) {
            btn.addEventListener('click', async () => {
                const iid = btn.getAttribute('data-vetting-toggle');
                const crumb = $('crumb-name');
                const name = btn.dataset.name || (crumb && crumb.textContent.trim()) || iid;
                btn.disabled = true;
                try {
                    const st = await ask(Object.assign({ instrument_id: iid, name }, summary(iid),
                                                       { on: btn.dataset.on === '1' }));
                    if (st) label(btn, { on: !!st.on, waiting: st.waiting || 0 });
                } finally { btn.disabled = false; }
            });
        }
        // shown once /api/live has answered (every subscriber gets a first {reset})
        const relabel = () => buttons.forEach(b => { label(b); b.hidden = false; });
        if (root.GCLive && root.GCLive.subscribe) {
            root.GCLive.subscribe(relabel);
            if (root.GCLive.start) root.GCLive.start();
        } else {
            relabel();
        }
    }

    root.GCVettingToggle = { ask };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
    else mount();
})(window);
