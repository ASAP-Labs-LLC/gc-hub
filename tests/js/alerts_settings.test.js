// alerts_settings.js (v9.3, spec §26): Settings → Alerts' pure parts. Alerts
// come as this browser's own notifications (Web Push): the state of "Alerts
// on this computer/phone" and what it tells the person to do, each device's
// line, the switches' save body (only what changed), the push key for the
// browser, the phone link and its QR code. ntfy is gone.
const A = require('../../static/js/alerts_settings.js');
const U = require('../../static/js/ui_logic.js');

const NOW = new Date(2026, 11, 4, 14, 28).getTime();
const at = (h, m) => new Date(2026, 11, 4, h, m).toISOString();
const HUB = 'https://gc.asaplabs.net';

module.exports = (t) => {
    // alerts_text.EVENTS (lane P) less "test"; D17's is "offline-runs"
    t.eq(A.EVENTS.map(e => e[0]), ['qc-failed', 'sequence-paused', 'qc-late', 'qc-no-limits', 'agent-offline', 'pc-used',
        'agent-restarted', 'offline-runs', 'sequence-started', 'run-starting', 'sequence-progress',
        'sequence-heartbeat', 'sequence-finished', 'qc-only-ended',
        'vetting-on', 'vetting-off', 'gc-stuck', 'run-aborted', 'gc-error', 'cs-crashed', 'cs-closed-unexpectedly',
        'cs-closed']);
    t.eq(A.eventRows({ 'sequence-started': false, mystery: true, 'qc-failed': true }), [
        { key: 'qc-failed', label: 'A QC failed', priority: 'urgent', on: true },
        { key: 'sequence-started', label: 'A sequence started', priority: 'default', on: false },
        { key: 'mystery', label: 'mystery', priority: 'default', on: true }]);
    t.eq(A.eventRows(null), []);

    // the switches: only what changed
    const cur = { events: { 'qc-failed': true, 'sequence-started': true }, devices: 2, ready: true };
    t.eq(A.saveBody({ events: { 'qc-failed': true, 'sequence-started': true } }, cur), { body: {}, error: null });
    t.eq(A.saveBody({ events: { 'qc-failed': true, 'sequence-started': false } }, cur),
        { body: { events: { 'sequence-started': false } }, error: null });
    t.eq(A.summaryText(cur), '2 devices have alerts on · 2 of 2 alerts switched on');
    t.eq(A.summaryText({ events: { a: true, b: false }, devices: 1 }), '1 device has alerts on · 1 of 2 alerts switched on');
    t.eq(A.summaryText({ events: {}, devices: 0 }), 'No device has alerts on yet');
    t.eq(A.summaryText(null), 'Checking…');

    // the hub's https address: the session's link_url when it is https, else gc.asaplabs.net
    t.eq(A.httpsHub('https://gc.example.org/'), 'https://gc.example.org');
    t.eq(A.httpsHub('http://asapsv1:5560'), HUB);
    t.eq(A.httpsHub(undefined), HUB);
    t.eq(A.phoneUrl(HUB), HUB + '/settings#alerts');

    // iPhone and iPad (iPadOS says "Macintosh" but has a touch screen)
    t.eq(A.isIOS({ userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X)', maxTouchPoints: 5 }), true);
    t.eq(A.isIOS({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', platform: 'MacIntel', maxTouchPoints: 5 }), true);
    t.eq(A.isIOS({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', platform: 'MacIntel', maxTouchPoints: 0 }), false);
    t.eq(A.isIOS({ userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131' }), false);
    t.eq(A.isIOS(null), false);

    // "Alerts on this computer/phone": one state, what it says, what can be done
    const ok = { secure: true, sw: true, push: true, notify: true, ios: false, standalone: false,
                 permission: 'default', subscribed: false, device: null };
    const st = (over) => A.deviceState(Object.assign({}, ok, over), NOW, HUB);
    let s = st({ secure: false });
    t.eq([s.key, s.tone, s.text, s.can], ['insecure', 'held',
        'Open https://gc.asaplabs.net to turn on alerts: browsers allow them only on the hub\'s secure address.',
        { toggle: false, test: false, takeOver: false }]);
    t.eq(s.action, { text: 'Open https://gc.asaplabs.net', href: HUB + '/settings#alerts' });
    s = st({ ios: true, push: false });
    t.eq([s.key, s.text, s.can.toggle], ['ios-install',
        'Add the hub to your Home Screen from Safari first: tap Share, then Add to Home Screen. Open GC Hub from ' +
        'the Home Screen, sign in, and turn alerts on there.', false]);
    t.eq(st({ ios: true, standalone: true }).key, 'off');                    // the Home Screen app can
    s = st({ push: false });
    t.eq([s.key, s.can.toggle], ['unsupported', false]);
    t.eq(s.text, "This browser can't show the hub's alerts. Use Chrome or Edge on a computer or an Android phone, " +
                 'or the hub\'s Home Screen app on an iPhone.');
    s = st({ permission: 'denied' });
    t.eq([s.key, s.tone, s.can.toggle], ['blocked', 'error', false]);
    t.eq(s.text, 'Notifications from the hub are blocked in this browser. In Chrome: click the icon left of the ' +
                 'address, open Site settings, set Notifications to Allow, then reload this page.');
    s = st({});
    t.eq([s.key, s.tone, s.on, s.can], ['off', 'never', false, { toggle: true, test: false, takeOver: false }]);
    t.eq(s.text, 'Off: this computer or phone gets no alerts.');
    // the browser has a subscription the hub doesn't list as yours: off until you turn it on
    t.eq(st({ permission: 'granted', subscribed: true }).key, 'off');
    // device: the hub's answer for this browser (GET /api/push/devices?here=<key>)
    const dev = { on: true, mine: true, id: 3, user_name: 'Ryan C', label: 'Chrome on Windows', last_ok_at: null,
                  last_error: null, last_error_at: null, test_ok_at: null };
    s = st({ permission: 'granted', subscribed: true, device: dev });
    t.eq([s.key, s.tone, s.on, s.can], ['on', 'final', true, { toggle: true, test: true, takeOver: false }]);
    t.eq(s.text, 'On: alerts show here as notifications, even with no hub tab open. Send a test to make sure.');
    s = st({ permission: 'granted', subscribed: true, device: Object.assign({}, dev, { test_ok_at: at(14, 20), last_ok_at: at(14, 20) }) });
    t.eq(s.text, 'On: alerts show here as notifications, even with no hub tab open. Last test sent ' + U.clockTime(at(14, 20), NOW) + '.');
    s = st({ permission: 'granted', subscribed: true, device: Object.assign({}, dev, {
        last_ok_at: at(13, 0), last_error: 'the push service answered HTTP 500', last_error_at: at(14, 2) }) });
    t.eq([s.key, s.tone], ['on', 'error']);
    t.eq(s.text, "On, but the last alert didn't reach it (" + U.clockTime(at(14, 2), NOW) +
                 ': the push service answered HTTP 500). Send a test to try again.');
    // an older error, then a delivery: fine again
    s = st({ permission: 'granted', subscribed: true, device: Object.assign({}, dev, {
        last_ok_at: at(14, 10), last_error: 'x', last_error_at: at(14, 2) }) });
    t.eq(s.tone, 'final');
    t.eq(st({ busy: true }).can, { toggle: false, test: false, takeOver: false });
    // a shared PC: on, turned on by someone else; it can be turned off or made yours, not tested
    s = st({ permission: 'granted', subscribed: true, device: Object.assign({}, dev, { mine: false, id: null, user_name: 'Sam P' }) });
    t.eq([s.key, s.tone, s.on, s.can], ['on-other', 'final', true, { toggle: true, test: false, takeOver: true }]);
    t.eq(s.text, 'On (turned on by Sam P): alerts show here as notifications, even with no hub tab open.');
    t.eq(s.owner, 'Sam P');
    s = st({ permission: 'granted', subscribed: true, device: Object.assign({}, dev, { mine: false, id: null, user_name: 'Sam P',
        last_error: 'the push service answered HTTP 500', last_error_at: at(14, 2) }) });
    t.eq([s.key, s.tone], ['on-other', 'error']);
    t.eq(s.text, "On (turned on by Sam P), but the last alert didn't reach it (" + U.clockTime(at(14, 2), NOW) +
                 ': the push service answered HTTP 500).');
    t.eq(A.takeOverText('Sam P'), 'Alerts on this computer or phone were turned on by Sam P. Make them yours? ' +
                                  'Every device gets every alert either way; only who manages it changes.');
    t.eq(A.offConfirmText('Sam P'), 'Turn alerts off on this computer or phone? Sam P turned them on.');
    t.eq(A.offConfirmText(null), null);

    // a device's line
    t.eq(A.deviceLine(Object.assign({}, dev, { endpoint_key: 'k1' }), NOW, 'k1'),
        { label: 'Chrome on Windows', here: true, delivered: 'No alert yet', error: '', lastAlert: 'None yet', lastError: '' });
    t.eq(A.deviceLine(Object.assign({}, dev, { endpoint_key: 'k2', last_ok_at: at(14, 10), last_error: 'the push service answered HTTP 429 (too many messages)',
                                               last_error_at: at(9, 5) }), NOW, 'k1'),
        { label: 'Chrome on Windows', here: false, delivered: 'Last alert ' + U.clockTime(at(14, 10), NOW),
          error: 'Last error ' + U.clockTime(at(9, 5), NOW) + ': the push service answered HTTP 429 (too many messages)',
          lastAlert: U.clockTime(at(14, 10), NOW),
          lastError: U.clockTime(at(9, 5), NOW) + ': the push service answered HTTP 429 (too many messages)' });
    // the hub's lower-case reasons as a sentence on their own
    t.eq(A.sentence('the push service could not be reached'), 'The push service could not be reached.');
    t.eq(A.sentence('Sent.'), 'Sent.');
    t.eq(A.sentence(''), '');
    // where the switch is no use, it isn't shown: the line says what to do instead
    t.eq(['insecure', 'ios-install', 'unsupported', 'blocked', 'off', 'on'].map(k => A.showsSwitch(k)),
        [false, false, false, false, true, true]);

    // review: a subscription the hub doesn't know (it answered 404/410 and dropped it) is dead:
    // turning on replaces it with a fresh one; one the hub knows (anyone's) is reused
    t.eq(A.needsFresh({ subscribed: true, device: null, listed: true }), true);
    t.eq(A.needsFresh({ subscribed: true, device: { on: true, mine: false }, listed: true }), false);
    t.eq(A.needsFresh({ subscribed: false, device: null, listed: true }), false);
    // re-review: never when the hub's answer didn't come (the list failed to load)
    t.eq(A.needsFresh({ subscribed: true, device: null, listed: false }), false);
    t.eq(A.needsFresh({ subscribed: true, device: null }), false);

    // review: the words name no one browser
    t.eq(A.NO_PERMISSION_TEXT, 'Alerts stay off: this browser did not get permission to show notifications.');

    // the push key, as PushManager.subscribe wants it
    t.eq(Array.from(A.keyBytes('BAEC_-8')), [4, 1, 2, 255, 239]);
    t.eq(A.validLabel('  Front desk  '), 'Front desk');
    t.eq(A.validLabel(''), null);
    t.eq(A.validLabel('x'.repeat(41)), null);

    // the QR code: one path of 1x1 squares for the dark modules, with a quiet margin
    const fake = { getModuleCount: () => 3, isDark: (r, c) => r === c };
    t.eq(A.qrPath(fake, 2), { size: 7, d: 'M2 2h1v1h-1z M3 3h1v1h-1z M4 4h1v1h-1z' });
};
