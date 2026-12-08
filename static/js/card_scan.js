/* card_scan.js: the sign-in page's card reader, as pure logic (window.GCCardScan
   in the browser, module.exports for tests/js/card_scan.test.js), plus attach(),
   its DOM wiring (v9.6: shared by login.js and the inline LabVision sign-in).

   The reader is a keyboard wedge: it "types" the card number and Enter in a
   burst a few milliseconds apart. login.js feeds every keydown here with the
   event's time and where focus is:

   * 'card'  - the card area (a button, never a text box): every character is
     the card's, kept in memory only, and Enter sends it (a stray Enter, or only
     spaces, is not an attempt). A key more than IDLE_MS after the last one
     starts afresh.
   * 'field' - the username or a password field. A character after a pause
     starts a run and is typed as usual ({type:'start'}: login.js notes the
     field's value and selection first). A second character within GAP_MS makes
     it a burst: login.js takes the first one back ({type:'hold'}) and every
     further one is held. A burst of MIN_LEN or more ending in Enter within
     GAP_MS is a scan ({type:'scan', code}): the field is left as it was before
     the burst and the form is not submitted. Anything else gives the held
     characters back to the field ({type:'flush', chars}): a slow key, an
     editing key, a shortcut, a short burst's Enter, GAP_MS of quiet (expire),
     or a forced flush (the field loses focus, the form is submitted).
   * 'secret' - a password field: the same as 'field', but a burst is a card
     only if it matches SECRET_CARD (all digits). /api/login/card sends the
     code to LabCore as both username and password, so a password manager
     typing a password and Enter must never land there: anything else is
     given back and the Enter submits the normal sign-in.
   * 'other' - focus on a button, the page: the same, with nothing to take back.
   `shortcut` (login.js: Ctrl/Cmd/Alt held, or a key held down repeating) makes
   a key a non-character: it gives held keys back and passes.

   A run that starts right after a fast non-character key (a password manager's
   auto-type: user, Tab, password, Enter) is never a scan: a card's burst
   always follows a pause. */
(function (root) {
    'use strict';
    const GAP_MS = 50;          // a reader's keys come closer than this; a person's rarely
    const MIN_LEN = 4;          // the shortest burst taken for a card
    const IDLE_MS = 1500;       // the card area forgets a key this old
    // What a card looks like when it is typed into a password field. Most
    // readers type decimal digits; change this once the lab's reader is known.
    const SECRET_CARD = /^[0-9]+$/;
    const MODIFIERS = new Set(['Shift', 'Control', 'Alt', 'AltGraph', 'Meta', 'CapsLock', 'Fn', 'OS']);

    function create(opts) {
        const o = opts || {};
        const gap = o.gapMs || GAP_MS;
        const minLen = o.minLen || MIN_LEN;
        const idle = o.idleMs || IDLE_MS;
        const secretCard = o.secretCard || SECRET_CARD;
        let last = -Infinity;           // the last non-modifier key
        let run = null;                 // {chars, lastAt, eligible, held}
        let card = { chars: [], lastAt: -Infinity };

        function giveBack() {
            const acts = run && run.held ? [{ type: 'flush', chars: run.chars.join('') }] : [];
            run = null;
            return acts;
        }

        function key(k, t, where, shortcut) {
            if (MODIFIERS.has(k)) return { prevent: false, acts: [] };
            const since = t - last;
            last = t;
            const isChar = typeof k === 'string' && k.length === 1 && !shortcut;

            if (where === 'card') {
                const acts = giveBack();
                if (k === 'Enter') {
                    const code = card.chars.join('').trim();
                    card.chars = [];
                    if (code) acts.push({ type: 'card', code });
                    return { prevent: true, acts };
                }
                if (isChar) {
                    if (t - card.lastAt > idle) card.chars = [];
                    card.chars.push(k);
                    card.lastAt = t;
                    return { prevent: true, acts };
                }
                if (k === 'Escape') card.chars = [];
                return { prevent: false, acts };
            }

            if (isChar) {
                if (run && t - run.lastAt <= gap) {
                    run.chars.push(k);
                    run.lastAt = t;
                    if (!run.eligible) return { prevent: false, acts: [] };
                    if (!run.held) {
                        run.held = true;
                        return { prevent: true, acts: [{ type: 'hold' }] };
                    }
                    return { prevent: true, acts: [] };
                }
                const acts = giveBack();
                run = { chars: [k], lastAt: t, eligible: since > gap, held: false, where };
                acts.push({ type: 'start' });
                return { prevent: false, acts };
            }

            if (k === 'Enter' && run && run.eligible && run.held && t - run.lastAt <= gap
                    && run.chars.length >= minLen
                    && (run.where !== 'secret' || secretCard.test(run.chars.join('')))) {
                const code = run.chars.join('');
                run = null;
                return { prevent: true, acts: [{ type: 'scan', code }] };
            }
            return { prevent: false, acts: giveBack() };
        }

        /** Give the held keys back once GAP_MS has passed without another. */
        function expire(t) {
            if (run && run.held && t - run.lastAt > gap) return giveBack();
            return [];
        }

        return {
            key,
            expire,
            flush: giveBack,
            held: () => !!(run && run.held),
        };
    }

    /** The DOM wiring, shared by the sign-in page (login.js) and v9.6's inline
        LabVision sign-in (sequence_builder.js). o = {card: the tap area (a
        button), onCard(code), scope?: only keys typed while the focus is inside
        it count (default: the whole page)}. Every keydown goes through
        create()'s rules; a burst typed into a field is taken back out of it
        and the field left as it was; held keys go back to their field on a
        click, the field losing focus, a pause, or flush() (call it before a
        form is submitted). Returns {flush, detach}. */
    function attach(o) {
        const scanner = create();
        const card = o.card;
        const scope = o.scope || null;
        let snap = null;          // the field a run started in: {el, value, start, end}
        let timer = null;

        function whereOf(el) {
            if (el === card) return 'card';
            if (el && el.tagName === 'INPUT' && el.type === 'password') return 'secret';   // digits only
            if (el && el.tagName === 'INPUT' && el.type === 'text') return 'field';
            return 'other';
        }
        const isField = (w) => w === 'field' || w === 'secret';
        const inScope = (el) => !scope || (!!el && scope.contains(el));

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
                        o.onCard(a.code);
                    }
                } else if (a.type === 'flush') {
                    // not a card after all: the keys go where they were typed
                    if (snap) {
                        snap.el.setRangeText(a.chars, snap.start, snap.end, 'end');
                        snap.el.dispatchEvent(new Event('input', { bubbles: true }));
                    }
                    snap = null;
                } else if (a.type === 'card') {
                    o.onCard(a.code);
                }
            }
        }

        function arm() {
            clearTimeout(timer);
            if (!scanner.held()) return;
            timer = setTimeout(() => {
                const acts = scanner.expire(performance.now());
                if (acts.length) apply(acts); else arm();
            }, GAP_MS + 10);
        }

        function onKey(ev) {
            if (ev.isComposing || !inScope(document.activeElement)) return;
            // a shortcut, or a key held down (auto-repeat: a reader never sends one), is not a character
            const r = scanner.key(ev.key, ev.timeStamp, whereOf(document.activeElement),
                                  ev.ctrlKey || ev.metaKey || ev.altKey || ev.repeat);
            if (r.prevent) ev.preventDefault();
            apply(r.acts);
            arm();
        }
        // held keys go back before anything else can read the field
        const onPointer = () => apply(scanner.flush());
        const onFocusOut = (ev) => { if (snap && ev.target === snap.el) apply(scanner.flush()); };
        // Safari does not focus a button on click
        const onClick = () => card.focus();
        document.addEventListener('keydown', onKey, true);
        document.addEventListener('pointerdown', onPointer, true);
        document.addEventListener('focusout', onFocusOut, true);
        card.addEventListener('click', onClick);
        return {
            flush: () => apply(scanner.flush()),
            detach() {
                clearTimeout(timer);
                document.removeEventListener('keydown', onKey, true);
                document.removeEventListener('pointerdown', onPointer, true);
                document.removeEventListener('focusout', onFocusOut, true);
                card.removeEventListener('click', onClick);
            },
        };
    }

    const api = { create, attach, GAP_MS, MIN_LEN, IDLE_MS, SECRET_CARD };
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else root.GCCardScan = api;
})(typeof window !== 'undefined' ? window : this);
