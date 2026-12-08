/* login.js: the sign-in page (templates/login.html). Card first (a keyboard
   wedge types the code and presses Enter), then LabLink username/password,
   then (LAN only) the admin-password break-glass. `next` is re-validated here
   (GCSession.safeNext) before the page goes there.

   The card: #card is a tap area (a button), not a text box. Every keydown on
   the page goes through card_scan.js (GCCardScan): on the card area the keys
   are the card's and stay in memory; in the username or a password field a
   reader's burst ending in Enter is taken back out of the field and sent as a
   card (in a password field only if it is all digits: a password must never
   reach /api/login/card), and anything else is typed as usual (see
   card_scan.js). */
(function () {
    'use strict';
    const $ = (id) => document.getElementById(id);
    const panel = $('login');
    const next = window.GCSession.safeNext(panel.getAttribute('data-next') || '/');
    const msg = $('msg');
    const card = $('card');
    let busy = false;

    function say(text, cls) { msg.textContent = text || ''; msg.className = cls || ''; }

    function setBusy(on) {
        busy = on;
        // the card area stays enabled: a disabled button would drop the focus the reader needs
        document.querySelectorAll('button:not(#card)').forEach((b) => { b.disabled = on; });
        card.setAttribute('aria-busy', on ? 'true' : 'false');
    }

    async function signIn(path, body) {
        if (busy) return;
        setBusy(true);
        say('Signing in…');
        try {
            const r = await fetch(path, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(Object.assign({ next }, body)),
            });
            const j = (await window.GCSession.readJson(r)).body || {};
            if (r.ok && !j.error) {
                say('Signed in as ' + (j.name || '') + '.', 'ok');
                window.location.assign(window.GCSession.safeNext(j.next || next));
                return;
            }
            say(j.error || ('HTTP ' + r.status), 'err');
            if (j.labcore_unavailable && $('admin-details')) $('admin-details').open = true;
        } catch (e) {
            say('The hub could not be reached: ' + e, 'err');
        } finally {
            setBusy(false);
        }
    }

    // ── the card reader (card_scan.js's attach: the same wiring as the inline
    //    LabVision sign-in's) ─────────────────────────────────────────────────
    const scan = window.GCCardScan.attach({ card, onCard: (code) => signIn('/api/login/card', { code }) });

    $('password-form').addEventListener('submit', (ev) => {
        ev.preventDefault();
        scan.flush();
        const pw = $('password');
        const body = { username: $('username').value.trim(), password: pw.value };
        pw.value = '';
        signIn('/api/login', body);
    });

    const adminForm = $('admin-form');
    if (adminForm) {
        adminForm.addEventListener('submit', (ev) => {
            ev.preventDefault();
            scan.flush();
            const pw = $('admin-password');
            const body = { password: pw.value };
            pw.value = '';
            signIn('/api/login/admin', body);
        });
    }

    card.focus();
})();
