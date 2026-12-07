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

    // ── the card reader ─────────────────────────────────────────────────────
    const scanner = window.GCCardScan.create();
    let snap = null;          // the field a run started in: {el, value, start, end}
    let timer = null;

    function whereOf(el) {
        if (el === card) return 'card';
        if (el && el.tagName === 'INPUT' && el.type === 'password') return 'secret';   // digits only
        if (el && el.tagName === 'INPUT' && el.type === 'text') return 'field';
        return 'other';
    }
    const isField = (w) => w === 'field' || w === 'secret';

    function apply(acts) {
        for (const a of acts) {
            if (a.type === 'start') {
                const el = document.activeElement;
                snap = isField(whereOf(el))
                    ? { el, value: el.value, start: el.selectionStart, end: el.selectionEnd } : null;
            } else if (a.type === 'hold' || a.type === 'scan') {
                // the burst's first key was typed before it was a burst: take it back
                if (snap) {
                    snap.el.value = snap.value;
                    snap.el.setSelectionRange(snap.start, snap.end);
                }
                if (a.type === 'scan') {
                    snap = null;
                    signIn('/api/login/card', { code: a.code });
                }
            } else if (a.type === 'flush') {
                // not a card after all: the keys go where they were typed
                if (snap) {
                    snap.el.setRangeText(a.chars, snap.start, snap.end, 'end');
                    snap.el.dispatchEvent(new Event('input', { bubbles: true }));
                }
                snap = null;
            } else if (a.type === 'card') {
                signIn('/api/login/card', { code: a.code });
            }
        }
    }

    function arm() {
        clearTimeout(timer);
        if (!scanner.held()) return;
        timer = setTimeout(() => {
            const acts = scanner.expire(performance.now());
            if (acts.length) apply(acts); else arm();
        }, window.GCCardScan.GAP_MS + 10);
    }

    document.addEventListener('keydown', (ev) => {
        if (ev.isComposing) return;
        // a shortcut, or a key held down (auto-repeat: a reader never sends one), is not a character
        const r = scanner.key(ev.key, ev.timeStamp, whereOf(document.activeElement),
                              ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat);
        if (r.prevent) ev.preventDefault();
        apply(r.acts);
        arm();
    }, true);
    // held keys go back before anything else can read the field
    document.addEventListener('pointerdown', () => apply(scanner.flush()), true);
    document.addEventListener('focusout', (ev) => {
        if (snap && ev.target === snap.el) apply(scanner.flush());
    }, true);
    // Safari does not focus a button on click
    card.addEventListener('click', () => card.focus());

    $('password-form').addEventListener('submit', (ev) => {
        ev.preventDefault();
        apply(scanner.flush());
        const pw = $('password');
        const body = { username: $('username').value.trim(), password: pw.value };
        pw.value = '';
        signIn('/api/login', body);
    });

    const adminForm = $('admin-form');
    if (adminForm) {
        adminForm.addEventListener('submit', (ev) => {
            ev.preventDefault();
            apply(scanner.flush());
            const pw = $('admin-password');
            const body = { password: pw.value };
            pw.value = '';
            signIn('/api/login/admin', body);
        });
    }

    card.focus();
})();
