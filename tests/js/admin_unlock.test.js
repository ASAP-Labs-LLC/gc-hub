// static/js/admin_unlock.js (v4.0 lane E): unlock admin once; the password is
// kept only in a closure for 15 minutes, then forgotten. No window.prompt (it
// shows the password in plain text) and never any storage.
const U = require('../../static/js/admin_unlock.js');

module.exports = (t) => {
    let now = 1000000;
    const u = U.createUnlock({ now: () => now });
    t.eq(U.TTL_MS, 15 * 60 * 1000);
    t.eq(u.get(), null);
    t.eq(u.isUnlocked(), false);
    t.eq(u.remainingMs(), 0);

    u.set('s3cret');
    t.eq(u.get(), 's3cret');
    t.eq(u.isUnlocked(), true);
    t.eq(u.remainingMs(), U.TTL_MS);
    now += 14 * 60 * 1000;
    t.eq(u.get(), 's3cret');                 // using it does not extend it
    t.eq(u.remainingMs(), 60 * 1000);
    t.eq(U.remainingText(u.remainingMs()), '1 min');
    t.eq(U.remainingText(14 * 60 * 1000 + 1), '15 min');
    t.eq(U.remainingText(20 * 1000), 'under a minute');
    now += 60 * 1000;
    t.eq(u.get(), null);                     // 15 minutes: gone
    t.eq(u.isUnlocked(), false);

    // an empty password is not an unlock; forget() locks at once
    u.set('');
    t.eq(u.isUnlocked(), false);
    u.set('again');
    const seen = [];
    const off = u.onChange((v) => seen.push(v));
    u.forget();
    t.eq(u.get(), null);
    t.eq(seen, [false]);
    u.set('x');
    t.eq(seen, [false, true]);
    off();
    u.forget();
    t.eq(seen, [false, true]);

    // two unlocks are independent (each page has its own closure)
    const a = U.createUnlock({ now: () => now });
    const b = U.createUnlock({ now: () => now });
    a.set('one');
    t.eq(b.get(), null);

    // the closure never leaks the password through JSON or string conversion
    a.set('topsecret');
    t.eq(JSON.stringify(a).includes('topsecret'), false);
    t.eq(String(a).includes('topsecret'), false);

    // v4.0 lane E2: the shell's gate (GCShell.adminPost, the unlock chip) is a
    // view of the page's closure, so there is ONE unlock per page
    const page = U.createUnlock({ now: () => now });
    const gate = U.gateFor(page);
    t.eq(gate.get(), null);
    gate.set('shared');
    t.eq(page.get(), 'shared');              // unlocking in the shell unlocks the page
    t.eq(gate.remainingMs(), U.TTL_MS);
    page.forget();
    t.eq(gate.get(), null);                  // Lock on the page locks the shell
    page.set('back');
    t.eq(gate.get(), 'back');
    gate.clear();
    t.eq(page.isUnlocked(), false);
    t.eq(JSON.stringify(gate).includes('back'), false);

    return busyRetries(t);
};

// v9 CI: the hub checks one admin password at a time per address; a request
// that arrives while another is checked is answered 403 {refusal: "busy",
// retry_after}. sendAdmin sends it again after retry_after + 0.2 s, at most 3
// times; never after a wrong password or "locked". The Response it resolves
// is unread (the caller reads it as before).
function reply(status, body) {
    const text = JSON.stringify(body);
    let read = false;
    const r = {
        status, ok: status >= 200 && status < 300,
        text() { if (read) throw new Error('body already read'); read = true; return Promise.resolve(text); },
        clone() { return reply(status, body); },
        get bodyUsed() { return read; },
    };
    return r;
}

function sender(answers) {
    const sent = [];
    const send = () => { sent.push(sent.length); return Promise.resolve(answers[Math.min(sent.length - 1, answers.length - 1)]); };
    return { send, sent };
}

async function busyRetries(t) {
    const BUSY = reply(403, { error: 'Another admin password check from this address is in progress. Try again in 1 s.',
                              refusal: 'busy', retry_after: 1.0 });
    const OK = reply(200, { ok: true });
    t.eq(U.BUSY_RETRIES, 3);

    // busy, then accepted: one wait of retry_after + 0.2 s, the OK answer unread
    let waits = [];
    const sleep = (ms) => { waits.push(ms); return Promise.resolve(); };
    let s = sender([BUSY, OK]);
    let r = await U.sendAdmin(s.send, { sleep });
    t.eq(s.sent.length, 2);
    t.eq(waits, [1200]);
    t.eq(r.status, 200);
    t.eq(r.bodyUsed, false);
    t.eq(JSON.parse(await r.text()), { ok: true });

    // the hub's own wait is used
    waits = [];
    s = sender([reply(403, { error: 'busy', refusal: 'busy', retry_after: 2.5 }), OK]);
    await U.sendAdmin(s.send, { sleep });
    t.eq(waits, [2700]);

    // still busy: sent again at most 3 times, then the last busy answer (unread)
    waits = [];
    s = sender([BUSY, BUSY, BUSY, BUSY, BUSY, OK]);
    r = await U.sendAdmin(s.send, { sleep });
    t.eq(s.sent.length, 4);
    t.eq(waits, [1200, 1200, 1200]);
    t.eq(r.status, 403);
    t.eq(r.bodyUsed, false);

    // a wrong password, "locked", "not-set", another 403 or a 4xx/5xx: never sent again
    for (const no of [reply(403, { error: 'Incorrect password', field: 'password' }),
                      reply(403, { error: 'Too many wrong admin passwords. Try again in 2 s.', refusal: 'locked', retry_after: 2 }),
                      reply(403, { error: 'No admin password has been set', refusal: 'not-set', setup_url: '/admin/setup' }),
                      reply(409, { error: 'busy', refusal: 'busy', retry_after: 1 }),
                      reply(500, { error: 'boom' }), reply(200, { ok: true })]) {
        waits = [];
        s = sender([no, OK]);
        r = await U.sendAdmin(s.send, { sleep });
        t.eq([s.sent.length, waits, r.status, r.bodyUsed], [1, [], no.status, false]);
    }

    // an answer that is not JSON (a proxy's page) is no "busy"
    const page = { status: 403, ok: false, text: () => Promise.resolve('<html>blocked</html>'),
                   clone() { return page; } };
    s = sender([page, OK]);
    t.eq((await U.sendAdmin(s.send, { sleep })).status, 403);
    t.eq(s.sent.length, 1);

    // without opts.sleep it really waits (a timer), then sends again
    s = sender([reply(403, { refusal: 'busy', retry_after: 0.01 }), OK]);
    const t0 = Date.now();
    t.eq((await U.sendAdmin(s.send)).status, 200);
    t.eq(Date.now() - t0 >= 200, true);

    // a "busy" 403 is no verdict on the password: the page keeps its unlock;
    // any other 403 forgets it
    t.eq(U.forgetsUnlock({ status: 403, body: { refusal: 'busy', retry_after: 1 } }), false);
    t.eq(U.forgetsUnlock({ status: 403, body: { error: 'Incorrect password' } }), true);
    t.eq(U.forgetsUnlock({ status: 403, body: { refusal: 'locked', retry_after: 4 } }), true);
    t.eq(U.forgetsUnlock({ status: 403 }), true);
    t.eq(U.forgetsUnlock({ status: 500, body: { refusal: 'busy' } }), false);
    t.eq(U.forgetsUnlock(null), false);
}
