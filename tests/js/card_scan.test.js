// The sign-in page's card reader (static/js/card_scan.js): a keyboard wedge
// "types" the card number and Enter in a fast burst. On the card area every
// key is the card's; anywhere else a burst ending in Enter is a scan, held
// out of the field it was typed into, and anything else is given back.
const { create, GAP_MS, MIN_LEN, SECRET_CARD } = require('../../static/js/card_scan.js');

function burst(s, chars, t0, where, step = 8) {
    const out = [];
    let t = t0;
    for (const c of chars) { out.push(s.key(c, t, where)); t += step; }
    return { out, t };
}

module.exports = (t) => {
    t.eq(GAP_MS, 50);
    t.eq(MIN_LEN, 4);
    t.eq(SECRET_CARD.test('0004512345'), true);
    t.eq(SECRET_CARD.test('04A1B2C3'), false);

    // ── the card area focused: every key is the card's, never shown ──────────
    let s = create();
    let r = burst(s, '0042', 1000, 'card', 30);
    t.eq(r.out.every((x) => x.prevent && x.acts.length === 0), true);
    t.eq(s.key('Enter', r.t, 'card'), { prevent: true, acts: [{ type: 'card', code: '0042' }] });
    // a stray Enter is not an attempt; nor is only whitespace
    t.eq(s.key('Enter', 5000, 'card'), { prevent: true, acts: [] });
    s.key(' ', 6000, 'card');
    t.eq(s.key('Enter', 6010, 'card'), { prevent: true, acts: [] });
    // a key left over from long ago is dropped before a new scan
    s.key('x', 7000, 'card');
    r = burst(s, '1234', 9000, 'card');
    t.eq(s.key('Enter', r.t, 'card').acts, [{ type: 'card', code: '1234' }]);
    // the code is trimmed, as the old field's value was
    r = burst(s, ' CARD-0042 ', 20000, 'card');
    t.eq(s.key('Enter', r.t, 'card').acts, [{ type: 'card', code: 'CARD-0042' }]);
    // Tab still leaves the card area; Shift is not a character
    t.eq(s.key('Tab', 30000, 'card'), { prevent: false, acts: [] });
    s.key('Shift', 31000, 'card'); s.key('C', 31002, 'card');
    t.eq(s.key('Enter', 31010, 'card').acts, [{ type: 'card', code: 'C' }]);

    // ── a scan while the username (or password) field has focus ─────────────
    s = create();
    t.eq(s.key('5', 1000, 'field'), { prevent: false, acts: [{ type: 'start' }] });   // typed, for now
    t.eq(s.key('5', 1008, 'field'), { prevent: true, acts: [{ type: 'hold' }] });      // a burst: take it back
    t.eq(s.key('0', 1016, 'field'), { prevent: true, acts: [] });
    t.eq(s.key('7', 1024, 'field'), { prevent: true, acts: [] });
    t.eq(s.key('Enter', 1032, 'field'), { prevent: true, acts: [{ type: 'scan', code: '5507' }] });
    t.eq(s.held(), false);

    // ── a person typing: nothing held, Enter submits the form ───────────────
    s = create();
    for (const [i, c] of [...'ryan c'].entries()) {
        t.eq(s.key(c, 1000 + i * 140, 'field'), { prevent: false, acts: [{ type: 'start' }] });
    }
    t.eq(s.key('Enter', 2000, 'field'), { prevent: false, acts: [] });

    // a fast burst with no Enter (key rollover, a test's send_keys) is given back
    s = create();
    r = burst(s, 'abc', 1000, 'field');
    t.eq(s.expire(r.t - 8 + GAP_MS), []);                          // not yet
    t.eq(s.expire(r.t - 8 + GAP_MS + 1), [{ type: 'flush', chars: 'abc' }]);
    t.eq(s.held(), false);
    // … or at once when a slow key, an editing key or a short Enter follows
    s = create();
    r = burst(s, 'ab', 1000, 'field');
    t.eq(s.key('c', r.t + 200, 'field'), { prevent: false, acts: [{ type: 'flush', chars: 'ab' }, { type: 'start' }] });
    s = create();
    r = burst(s, 'ab', 1000, 'field');
    t.eq(s.key('Backspace', r.t, 'field'), { prevent: false, acts: [{ type: 'flush', chars: 'ab' }] });
    s = create();
    r = burst(s, 'abc', 1000, 'field');                           // shorter than MIN_LEN
    t.eq(s.key('Enter', r.t, 'field'), { prevent: false, acts: [{ type: 'flush', chars: 'abc' }] });
    // a forced flush (the field loses focus, the form is submitted, a click)
    s = create();
    burst(s, 'pw12', 1000, 'field');
    t.eq(s.flush(), [{ type: 'flush', chars: 'pw12' }]);
    t.eq(s.flush(), []);
    // Ctrl+V and other shortcuts are not characters
    s = create();
    r = burst(s, 'ab', 1000, 'field');
    t.eq(s.key('v', r.t, 'field', true), { prevent: false, acts: [{ type: 'flush', chars: 'ab' }] });

    // a key held down repeats fast: login.js passes repeats as non-characters
    s = create();
    t.eq(s.key('a', 1000, 'field'), { prevent: false, acts: [{ type: 'start' }] });
    t.eq(s.key('a', 1030, 'field', true), { prevent: false, acts: [] });
    t.eq(s.key('a', 1060, 'field', true), { prevent: false, acts: [] });
    t.eq(s.key('Enter', 1070, 'field'), { prevent: false, acts: [] });

    // the username field keeps the rule for any characters
    s = create();
    r = burst(s, 'CARD-0042', 1000, 'field');
    t.eq(s.key('Enter', r.t, 'field'), { prevent: true, acts: [{ type: 'scan', code: 'CARD-0042' }] });

    // ── a password field ('secret'): a card only if every character is a digit ──
    // /api/login/card sends the code to LabCore as username and password, so a
    // real password must never go there.
    s = create();
    r = burst(s, '90817263', 1000, 'secret');
    t.eq(r.out[1], { prevent: true, acts: [{ type: 'hold' }] });
    t.eq(s.key('Enter', r.t, 'secret'), { prevent: true, acts: [{ type: 'scan', code: '90817263' }] });
    // a password manager typing only the password and Enter: typed, then submitted
    s = create();
    r = burst(s, 'Hunter2!x', 1000, 'secret');
    t.eq(s.key('Enter', r.t, 'secret'), { prevent: false, acts: [{ type: 'flush', chars: 'Hunter2!x' }] });
    t.eq(s.held(), false);
    // digits with a letter or a space among them are typing too
    s = create();
    r = burst(s, '1234a678', 1000, 'secret');
    t.eq(s.key('Enter', r.t, 'secret').acts, [{ type: 'flush', chars: '1234a678' }]);
    s = create();
    r = burst(s, '1234 5678', 1000, 'secret');
    t.eq(s.key('Enter', r.t, 'secret').acts, [{ type: 'flush', chars: '1234 5678' }]);
    // the card area and the rest of the page are not password fields
    s = create();
    r = burst(s, 'A1B2', 1000, 'other');
    t.eq(s.key('Enter', r.t, 'other').acts, [{ type: 'scan', code: 'A1B2' }]);

    // ── a password manager's auto-type: user, Tab, password, Enter ──────────
    // The password burst starts right after a fast Tab, which a card never
    // does, so it is typed and submitted as it is, never taken as a scan.
    s = create();
    r = burst(s, 'bob', 1000, 'field', 5);
    t.eq(s.key('Tab', r.t, 'field'), { prevent: false, acts: [{ type: 'flush', chars: 'bob' }] });
    r = burst(s, '20182022', r.t + 5, 'secret', 5);      // even an all-digit password
    t.eq(r.out.every((x) => !x.prevent && x.acts.every((a) => a.type !== 'hold')), true);
    t.eq(s.key('Enter', r.t, 'secret'), { prevent: false, acts: [] });

    // ── focus on a button or the page: the scan still counts ───────────────
    s = create();
    t.eq(s.key('1', 1000, 'other'), { prevent: false, acts: [{ type: 'start' }] });
    t.eq(s.key('2', 1008, 'other'), { prevent: true, acts: [{ type: 'hold' }] });
    s.key('3', 1016, 'other'); s.key('4', 1024, 'other');
    t.eq(s.key('Enter', 1032, 'other'), { prevent: true, acts: [{ type: 'scan', code: '1234' }] });
    // a person's single Space or Enter on a button still works
    t.eq(s.key(' ', 5000, 'other'), { prevent: false, acts: [{ type: 'start' }] });
    t.eq(s.key('Enter', 9000, 'other'), { prevent: false, acts: [] });

    // focus moving to the card area mid-burst gives the field its keys back
    s = create();
    burst(s, 'ab', 1000, 'field');
    t.eq(s.key('c', 1016, 'card'), { prevent: true, acts: [{ type: 'flush', chars: 'ab' }] });
};
