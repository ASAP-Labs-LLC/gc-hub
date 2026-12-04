// alerts_settings.js (v9 lane U): Settings → Alerts' pure parts: the event
// list in plain words, the status line, the subscribe link, the topic rule,
// the save body (only what changed; "generate" makes a topic on the hub;
// a token is kept unless replaced or removed) and the QR code's SVG path.
const A = require('../../static/js/alerts_settings.js');
const U = require('../../static/js/ui_logic.js');

const NOW = new Date(2026, 11, 1, 14, 28).getTime();

module.exports = (t) => {
    // alerts_text.EVENTS (lane P) less "test"; D17's is "offline-runs"
    t.eq(A.EVENTS.map(e => e[0]), ['qc-failed', 'sequence-paused', 'qc-late', 'qc-no-limits', 'agent-offline', 'pc-used',
        'agent-restarted', 'offline-runs', 'sequence-started', 'sequence-finished', 'qc-only-ended',
        'vetting-on', 'vetting-off',     // lane W (spec §23)
        'gc-stuck', 'run-aborted', 'gc-error', 'cs-crashed', 'cs-closed-unexpectedly', 'cs-closed']);   // v9.1 (spec §24)
    t.eq(A.eventRows({ 'run-aborted': true, 'gc-error': false }).map(r => [r.key, r.label, r.on]), [
        ['run-aborted', 'A run is stopped by an instrument error', true],
        ['gc-error', 'ChemStation shows an error for over a minute', false]]);
    t.eq(A.eventRows({ 'cs-closed-unexpectedly': true }), [
        { key: 'cs-closed-unexpectedly', label: 'ChemStation closed unexpectedly', priority: 'urgent', on: true }]);
    t.eq(A.eventRows({ 'vetting-on': true }), [
        { key: 'vetting-on', label: "LEM isn't reading a GC: results wait for approval", priority: 'high', on: true }]);
    // the hub's events, in this order; one the page doesn't know keeps its key as its label
    t.eq(A.eventRows({ 'sequence-started': false, mystery: true, 'qc-failed': true }), [
        { key: 'qc-failed', label: 'A QC failed', priority: 'urgent', on: true },
        { key: 'sequence-started', label: 'A sequence started', priority: 'default', on: false },
        { key: 'mystery', label: 'mystery', priority: 'default', on: true }]);
    t.eq(A.eventRows(null), []);

    t.eq(A.host('https://ntfy.sh/'), 'ntfy.sh');
    t.eq(A.host('https://push.example.com:8443'), 'push.example.com:8443');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh', topic: 'abc', subscribe_url: null }), 'https://ntfy.sh/abc');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh/', topic: 'abc', subscribe_url: 'https://ntfy.sh/abc' }), 'https://ntfy.sh/abc');
    t.eq(A.subscribeUrl({ server: 'https://ntfy.sh', topic: null }), null);
    t.eq(A.validTopic('a_B-9'), true);
    t.eq(A.validTopic('bad topic'), false);
    t.eq(A.validTopic(''), false);
    t.eq(A.validTopic('x'.repeat(65)), false);

    t.eq(A.statusText(null, NOW), { text: 'Checking…', tone: 'never' });
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: null, events: {} }, NOW),
        { text: 'Not set up: make a topic, save, then send a test to your phone.', tone: 'held' });
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: 'abc', test_sent_at: null, events: { a: true } }, NOW),
        { text: 'Sending to ntfy.sh/abc · send a test to finish setting up (run setup item 6).', tone: 'held' });
    const sent = new Date(2026, 11, 1, 14, 20).toISOString();
    t.eq(A.statusText({ server: 'https://ntfy.sh', topic: 'abc', test_sent_at: sent, events: { a: true, b: false, c: true } }, NOW),
        { text: 'Sending to ntfy.sh/abc · 2 of 3 alerts on · test sent ' + U.clockTime(sent, NOW), tone: 'final' });

    // the save body: only what changed
    const cur = { server: 'https://ntfy.sh', topic: 'abc', has_token: true, events: { 'qc-failed': true, 'sequence-started': true } };
    t.eq(A.saveBody({ server: 'https://ntfy.sh', topic: 'abc', token: '', tokenClear: false,
                      events: { 'qc-failed': true, 'sequence-started': true } }, cur), { body: {}, error: null });
    t.eq(A.saveBody({ server: ' https://push.example.com ', topic: 'xyz', token: 'tk_1', tokenClear: false,
                      events: { 'qc-failed': true, 'sequence-started': false } }, cur),
        { body: { server: 'https://push.example.com', topic: 'xyz', token: 'tk_1', events: { 'sequence-started': false } }, error: null });
    // an empty server is the default (no change here); an empty topic clears it; Remove the token clears it
    t.eq(A.saveBody({ server: '', topic: '', token: 'ignored', tokenClear: true, events: {} }, cur),
        { body: { topic: '', token: '' }, error: null });
    t.eq(A.saveBody({ server: 'https://ntfy.sh', topic: 'bad topic', token: '', tokenClear: false, events: {} }, cur).error,
        'A topic is 1–64 letters, digits, _ or -.');
    // the form edits the SAVED server; NTFY_URL (server_source) may send elsewhere
    const env = { server: 'http://127.0.0.1:9', server_source: 'NTFY_URL', saved_server: 'https://ntfy.sh', topic: 'abc',
                  has_token: false, events: {} };
    t.eq(A.formServer(env), 'https://ntfy.sh');
    t.eq(A.formServer({ server: 'https://ntfy.sh' }), 'https://ntfy.sh');
    t.eq(A.saveBody({ server: 'https://ntfy.sh', topic: 'abc', token: '', tokenClear: false, events: {} }, env), { body: {}, error: null });
    t.eq(A.saveBody({ server: 'https://push.example.com', topic: 'abc', token: '', tokenClear: false, events: {} }, env),
        { body: { server: 'https://push.example.com' }, error: null });
    t.eq(A.saveBody({ server: 'http://push.example.com', topic: 'abc', token: '', tokenClear: false, events: {} }, env).error,
        'The ntfy server must be an https:// address (https://host or https://host:port, no path).');
    t.eq(A.overrideText(env), 'Alerts go to http://127.0.0.1:9 for now: NTFY_URL is set on the server, and wins over the address above.');
    t.eq(A.overrideText({ server: 'https://ntfy.sh', server_source: 'saved' }), '');

    // the QR code: one path of 1x1 squares for the dark modules, with a quiet margin
    const fake = { getModuleCount: () => 3, isDark: (r, c) => r === c };
    t.eq(A.qrPath(fake, 2), { size: 7, d: 'M2 2h1v1h-1z M3 3h1v1h-1z M4 4h1v1h-1z' });
};
