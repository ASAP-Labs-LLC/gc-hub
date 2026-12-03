/* vetting_page.js (v9 lane W; spec D19, §23): the Vetting page's DOM.
   Reads GET /api/vetting (every GC: on/off, batches, sent before, and who is
   signed in); follows /api/live (a vetting or sample change reloads it in
   the background). Approve opens #approve-dialog: what is approved, a red
   warning and a tick when the batch's QC failed or wasn't judged, a required
   comment, and the owner (the signed-in account; no admin password). Turning
   vetting on or off is an admin action (GCShell.adminPost). Every string is
   set with textContent; the words are GCVetting's. */
(function () {
    'use strict';
    const V = window.GCVetting;
    const SH = window.GCShell;
    const h = SH.h;
    const $ = (id) => document.getElementById(id);
    const S = { data: null, loading: false, again: false, dialog: null };

    const fmt = (iso) => (window.GCUi && iso ? window.GCUi.clockTime(iso) : (iso || ''));

    const readJson = (r) => window.GCSession.readJson(r);   // a web page where data was expected is a sentence

    async function load(background) {
        if (S.loading) { S.again = true; return; }
        S.loading = true;
        try {
            const opts = { cache: 'no-store', headers: { Accept: 'application/json' } };
            const r = background && window.GCLive && window.GCLive.bgFetch
                ? await window.GCLive.bgFetch('/api/vetting', opts) : await fetch('/api/vetting', opts);
            const out = await readJson(r);
            if (out.status !== 200 || !out.body) {
                showError(V.answerText(out.status, out.body));
                return;
            }
            showError('');
            S.data = out.body;
            render();
        } catch (e) {
            showError('The hub could not be reached: ' + (e && e.message ? e.message : e));
        } finally {
            S.loading = false;
            if (S.again) { S.again = false; load(true); }
        }
    }

    function showError(text) {
        const el = $('vet-error');
        el.hidden = !text;
        el.textContent = text || '';
    }

    function render() {
        const d = S.data;
        const total = Number(d.waiting) || 0;
        $('vet-total').textContent = V.pageTotal(total);
        const pill = $('vet-total-pill');
        pill.hidden = !total;
        pill.className = 'pill held';
        pill.replaceChildren(SH.glyph('held'), h('span', { text: V.waitingText(total) }));
        const host = $('vet-gcs');
        const gcs = (d.instruments || []).slice().sort((a, b) =>
            (Number(b.on) - Number(a.on)) || ((b.waiting || 0) - (a.waiting || 0))
            || String(a.name || a.instrument_id).localeCompare(String(b.name || b.instrument_id)));
        host.replaceChildren(...gcs.map(gcSection));
        if (!gcs.length) host.append(h('p', { className: 'empty-note', text: 'No GCs yet.' }));
    }

    function gcSection(g) {
        const st = V.statusLine(g, fmt);
        const tg = V.toggleModel(g);
        const name = g.name || g.instrument_id;
        const head = h('div', { className: 'vet-gc-head' },
            h('h2', { text: name }),
            h('span', { className: 'pill ' + st.tone, 'data-testid': 'vet-gc-pill' }, SH.glyph(st.tone), h('span', { text: st.pill })),
            h('span', { className: 'vet-gc-line', 'data-testid': 'vet-gc-line', text: st.text }),
            h('span', { className: 'spacer' }),
            h('a', { className: 'btn btn-ghost btn-sm', href: '/instruments/' + encodeURIComponent(g.instrument_id) + '/run', text: 'Run page' }),
            h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'vet-toggle',
                          text: tg.label, onclick: () => toggle(g) }));
        const body = [head];
        const sent = V.sentBeforeText(g.sent_before);
        if (sent) {
            const list = h('ul', { className: 'vet-sent-list' }, ...(g.sent_before.samples || []).map(s =>
                h('li', {}, h('a', { href: s.open_url, text: s.lab_id || ('#' + s.sample_id) }),
                  h('span', { className: 'caption', text: ' ' + V.shortTime(s.injection_dt) }))));
            body.push(h('details', { className: 'vet-sent', 'data-testid': 'vet-sent-before' },
                h('summary', { text: sent }), list));
        }
        const batches = g.batches || [];
        if (!batches.length) {
            body.push(h('p', { className: 'empty-note', 'data-testid': 'vet-empty',
                               text: g.on ? 'Nothing waits yet. New results of ' + name + ' will.' : 'Nothing waits.' }));
        } else {
            body.push(...batches.map(b => batchCard(g, b)));
        }
        return h('section', { className: 'card vet-gc', 'data-testid': 'vet-gc', 'data-instrument': g.instrument_id,
                              'aria-label': name }, ...body);
    }

    function batchCard(g, b) {
        const q = V.qcSummary(b.qc);
        const ids = b.samples.map(s => s.sample_id);
        const head = h('div', { className: 'vb-head' },
            h('h3', {}, b.qc ? h('a', { href: b.qc.open_url, text: V.batchTitle(b) }) : V.batchTitle(b)),
            h('span', { className: 'pill ' + q.tone, 'data-testid': 'vb-qc-pill' }, SH.glyph(q.tone), h('span', { text: q.label })),
            h('span', { className: 'vb-meta caption', text: V.batchMeta(b) }),
            h('span', { className: 'spacer' }),
            h('button', { type: 'button', className: 'btn btn-sm vb-approve', 'data-testid': 'vb-approve',
                          text: 'Approve batch (' + ids.length + ')', onclick: () => openDialog(g, b, ids) }));
        const parts = [head];
        if (q.reason) parts.push(h('p', { className: 'vb-reason ' + q.tone, 'data-testid': 'vb-reason', text: q.reason }));
        const cuts = V.cutRows(b.qc);
        if (cuts.length) {
            parts.push(h('div', { className: 'vb-scroll' }, h('table', { className: 'tbl vb-cuts', 'data-testid': 'vb-cuts' },
                h('caption', { className: 'caption', text: V.limitsNote(b.qc, fmt) }),
                h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: 'QC cut' }), h('th', { scope: 'col', text: 'Result' }),
                                 h('th', { scope: 'col', text: 'Limits (LEM)' }), h('th', { scope: 'col', text: 'In limits' }))),
                h('tbody', {}, ...cuts.map(c => h('tr', { className: c.ok ? '' : 'out' },
                    h('th', { scope: 'row', text: c.name }), h('td', { className: 'num', text: c.value }),
                    h('td', { className: 'num', text: c.limits }),
                    h('td', {}, SH.glyph(c.ok ? 'final' : 'error'), h('span', { text: ' ' + c.verdict }))))))));
        } else if (b.qc) {
            parts.push(h('p', { className: 'caption', text: V.limitsNote(b.qc, fmt) }));
        }
        parts.push(h('div', { className: 'vb-scroll' }, h('table', { className: 'tbl vb-samples', 'data-testid': 'vb-samples' },
            h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: 'Lab ID' }), h('th', { scope: 'col', text: 'Injected' }),
                             h('th', { scope: 'col', text: 'Status' }), h('th', { scope: 'col', text: 'Flags' }),
                             h('th', { scope: 'col' }, h('span', { className: 'visually-hidden', text: 'Approve' })))),
            h('tbody', {}, ...b.samples.map(s => h('tr', { 'data-testid': 'vb-sample', 'data-sample': s.sample_id },
                h('th', { scope: 'row' }, h('a', { href: s.open_url, text: s.lab_id || ('#' + s.sample_id) }),
                  V.kindLabel(s.kind) ? h('span', { className: 'tag', text: V.kindLabel(s.kind) }) : null),
                h('td', { text: V.shortTime(s.injection_dt) }),
                h('td', { text: s.status }),
                h('td', { className: 'caption', text: [...(s.flags || []), s.review_note].filter(Boolean).join(' · ') }),
                h('td', { className: 'act' }, h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'vb-approve-one',
                    'aria-label': 'Approve ' + (s.lab_id || s.sample_id) + ' alone', text: 'Approve',
                    onclick: () => openDialog(g, b, [s.sample_id]) }))))))));
        return h('article', { className: 'vet-batch', 'data-testid': 'vet-batch', 'data-key': b.key }, ...parts);
    }

    // ── the approval pop-up ─────────────────────────────────────────────
    function openDialog(g, b, ids) {
        const me = (S.data && S.data.me) || null;
        const m = V.dialogModel(g, b, ids, me);
        S.dialog = { g, b, ids, m };
        $('ap-title').textContent = m.title;
        $('ap-qc').textContent = m.qc;
        const chosen = new Set(ids);
        $('ap-samples').replaceChildren(...b.samples.filter(s => chosen.has(s.sample_id)).map(s =>
            h('li', {}, h('b', { text: s.lab_id || ('#' + s.sample_id) }),
              h('span', { className: 'caption', text: ' ' + [V.kindLabel(s.kind), V.shortTime(s.injection_dt)].filter(Boolean).join(' · ') }))));
        $('ap-warn').hidden = !m.warn;
        $('ap-warn').textContent = m.warn || '';
        $('ap-tick-wrap').hidden = !m.tick;
        $('ap-tick-text').textContent = m.tick || '';
        $('ap-tick').checked = false;
        $('ap-comment').value = '';
        $('ap-comment').disabled = !!m.blocked;
        $('ap-owner').textContent = m.blocked || m.owner;
        $('ap-owner').className = 'caption ap-owner' + (m.blocked ? ' blocked' : '');
        $('ap-ok').textContent = m.ok;
        $('ap-error').hidden = true;
        sync();
        const dlg = $('approve-dialog');
        if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
        (m.blocked ? $('ap-cancel') : $('ap-comment')).focus();
    }

    function sync() {
        const d = S.dialog;
        if (!d) return;
        const text = $('ap-comment').value;
        $('ap-count').textContent = V.commentCount(text) + (V.commentProblem(text) && text.trim() ? ' · ' + V.commentProblem(text) : '');
        $('ap-ok').disabled = !V.canConfirm({ comment: text, ticked: $('ap-tick').checked,
                                              needsOverride: d.m.needsOverride, canApprove: !d.m.blocked });
    }

    function closeDialog() {
        const dlg = $('approve-dialog');
        if (dlg.open) dlg.close();
        S.dialog = null;
    }

    async function confirmDialog(ev) {
        ev.preventDefault();
        const d = S.dialog;
        if (!d) return;
        sync();
        if ($('ap-ok').disabled) return;
        $('ap-ok').disabled = true;
        const body = V.approveBody(d.ids, $('ap-comment').value, $('ap-tick').checked, d.m.needsOverride);
        let out;
        try {
            const r = await fetch('/api/vetting/approve', { method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body) });
            out = await readJson(r);
        } catch (e) {
            out = { status: 0, body: { error: 'The hub could not be reached: ' + (e && e.message ? e.message : e) } };
        }
        if (out.status === 200) {
            closeDialog();
            SH.toast(V.answerText(200, out.body));
            load(false);
            return;
        }
        $('ap-error').hidden = false;
        $('ap-error').textContent = V.answerText(out.status, out.body);
        sync();
        if (out.status === 409) load(true);
    }

    // ── vetting on/off (admin: GCShell.adminPost, which sends through
    //    GCAdminUnlock.sendAdmin, so a "busy" password check is retried) ──
    async function toggle(g) {
        const tg = V.toggleModel(g);
        const ans = window.GCConfirm ? await window.GCConfirm.ask({
            title: tg.title, text: tg.text, ok: tg.ok, danger: !tg.on,
            input: tg.input, inputRequired: !!tg.input }) : null;
        if (!ans) return;
        const r = await SH.adminPost('/api/admin/instruments/' + encodeURIComponent(g.instrument_id) + '/vetting',
                                     tg.on ? { on: true, reason: ans.input } : { on: false },
                                     { reason: tg.title });
        if (r && r.status === 200) SH.toast(tg.on ? 'Vetting is on for ' + (g.name || g.instrument_id) + '.'
                                                  : 'Vetting is off for ' + (g.name || g.instrument_id) + '.');
        load(false);
    }

    function mount() {
        $('ap-form').addEventListener('submit', confirmDialog);
        $('ap-cancel').addEventListener('click', closeDialog);
        $('approve-dialog').addEventListener('cancel', (e) => { e.preventDefault(); closeDialog(); });
        $('ap-comment').addEventListener('input', sync);
        $('ap-tick').addEventListener('change', sync);
        if (window.GCLive && window.GCLive.subscribe) {
            window.GCLive.subscribe((u) => {
                if (!u) return;
                if (u.reset || (u.kinds || []).includes('vetting')) load(true);
            });
        }
        load(false);
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
    else mount();
})();
