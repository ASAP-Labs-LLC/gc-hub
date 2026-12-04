// sw.js (v9.3, spec §26): the service worker's pure parts. A push carries
// {title, body, tag, url, urgent}; anything else shows a plain "GC hub"
// alert. Only a hub path is ever opened (never another site). A click
// focuses a hub tab already showing that page, else turns an open hub tab to
// it, else opens a window.
const S = require('../../static/js/sw.js');

const ORIGIN = 'https://gc.asaplabs.net';

module.exports = (t) => {
    const full = { title: 'GC-2: QC failed', body: 'Held before vial 13.', tag: 'gc:qc-failed:41',
                   url: '/instruments/gc2/run', urgent: true };
    t.eq(S.parsePush(JSON.stringify(full)), full);
    // missing or wrong fields fall back to plain words; a non-path url opens the hub's home
    t.eq(S.parsePush(''), { title: 'GC hub', body: '', tag: 'gc:alert', url: '/', urgent: false });
    t.eq(S.parsePush('not json'), { title: 'GC hub', body: 'not json', tag: 'gc:alert', url: '/', urgent: false });
    t.eq(S.parsePush('null'), { title: 'GC hub', body: '', tag: 'gc:alert', url: '/', urgent: false });
    t.eq(S.parsePush(JSON.stringify({ title: 7, body: ['x'], tag: '', url: 'https://evil.example/x', urgent: 'yes' })),
        { title: 'GC hub', body: '', tag: 'gc:alert', url: '/', urgent: false });
    t.eq(S.parsePush(JSON.stringify({ title: 'T', url: '//evil.example/x' })).url, '/');
    t.eq(S.parsePush(JSON.stringify({ title: 'T', url: '/\\evil.example' })).url, '/');
    t.eq(S.parsePush(JSON.stringify({ title: 'T', url: 'javascript:alert(1)' })).url, '/');
    t.eq(S.parsePush(JSON.stringify({ title: 'T', url: '/vetting' })).url, '/vetting');
    t.eq(S.parsePush(JSON.stringify({ title: 'x'.repeat(500) })).title.length, 200);

    // what showNotification gets: urgent stays until clicked; the tag replaces a repeat
    t.eq(S.notificationOptions(full, '/static/icons/gc-hub-192.png'), {
        body: 'Held before vial 13.', tag: 'gc:qc-failed:41', renotify: true, requireInteraction: true,
        icon: '/static/icons/gc-hub-192.png', badge: '/static/icons/gc-hub-badge-96.png',
        data: { url: '/instruments/gc2/run' } });
    t.eq(S.notificationOptions(S.parsePush(''), S.ICON).requireInteraction, false);

    // the page a click opens: on this origin only
    t.eq(S.targetUrl({ url: '/instruments/gc2/run' }, ORIGIN), ORIGIN + '/instruments/gc2/run');
    t.eq(S.targetUrl({ url: 'https://evil.example/' }, ORIGIN), ORIGIN + '/');
    t.eq(S.targetUrl(null, ORIGIN), ORIGIN + '/');
    t.eq(S.targetUrl({ url: '/settings#alerts' }, ORIGIN), ORIGIN + '/settings#alerts');

    // which window: the one on that page, else any hub tab (turned to it), else a new one
    const a = { url: ORIGIN + '/samples', focused: false };
    const b = { url: ORIGIN + '/instruments/gc2/run', focused: false };
    const other = { url: 'https://elsewhere.example/', focused: true };
    t.eq(S.pickClient([a, b], ORIGIN + '/instruments/gc2/run', ORIGIN), { client: b, navigate: false });
    t.eq(S.pickClient([other, a], ORIGIN + '/vetting', ORIGIN), { client: a, navigate: true });
    t.eq(S.pickClient([other], ORIGIN + '/vetting', ORIGIN), { client: null, navigate: false });
    t.eq(S.pickClient([], ORIGIN + '/', ORIGIN), { client: null, navigate: false });
    const focused = { url: ORIGIN + '/results', focused: true };
    t.eq(S.pickClient([a, focused], ORIGIN + '/vetting', ORIGIN), { client: focused, navigate: true });
};
