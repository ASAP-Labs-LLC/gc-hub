/* sw.js (v9.3, spec §26): the hub's service worker, served at /sw.js (scope
   /, Service-Worker-Allowed: /). It does two things and nothing else:
   - push: show the alert the hub sent ({title, body, tag, url, urgent});
     urgent ones stay on screen until clicked (requireInteraction), and the
     tag (the alert's dedupe key) makes a repeat replace the earlier one.
   - notificationclick: focus a hub tab already on that page, else turn an
     open hub tab to it, else open a window on it. Only hub paths are opened.
   It caches nothing and has no fetch handler: every request goes to the
   network exactly as without it. Pure parts are module.exports for
   tests/js/sw.test.js. */
(function (root) {
    'use strict';
    const ICON = '/static/icons/gc-hub-192.png';
    const BADGE = '/static/icons/gc-hub-badge-96.png';
    const PLAIN = { title: 'GC hub', body: '', tag: 'gc:alert', url: '/', urgent: false };

    function text(v, max) { return typeof v === 'string' ? v.slice(0, max) : ''; }

    /** A hub path ("/x"), never another site ("//host", "/\\host", "https:"). */
    function hubPath(v) {
        return (typeof v === 'string' && /^\/(?![\/\\])/.test(v)) ? v.slice(0, 2000) : '/';
    }

    /** The push message's text → what to show; anything malformed shows plain words. */
    function parsePush(raw) {
        let m = null;
        try { m = JSON.parse(raw); } catch (_e) {
            return Object.assign({}, PLAIN, { body: text(raw, 1500) });
        }
        if (!m || typeof m !== 'object' || Array.isArray(m)) return Object.assign({}, PLAIN);
        return {
            title: text(m.title, 200) || PLAIN.title,
            body: text(m.body, 1500),
            tag: text(m.tag, 120) || PLAIN.tag,
            url: hubPath(m.url),
            urgent: m.urgent === true,
        };
    }

    function notificationOptions(msg, icon) {
        return { body: msg.body, tag: msg.tag, renotify: true, requireInteraction: msg.urgent === true,
                 icon: icon || ICON, badge: BADGE, data: { url: msg.url } };
    }

    /** The absolute URL a click opens: the alert's hub path on this origin. */
    function targetUrl(data, origin) {
        return origin + hubPath(data && data.url);
    }

    /** {client, navigate}: a hub window already on url (focus it), else a hub
        window to turn to url (the focused one first), else none. */
    function pickClient(list, url, origin) {
        const hub = (list || []).filter(c => c && typeof c.url === 'string' &&
                                             (c.url === origin || c.url.indexOf(origin + '/') === 0));
        const same = hub.find(c => c.url === url);
        if (same) return { client: same, navigate: false };
        const any = hub.find(c => c.focused) || hub[0];
        return any ? { client: any, navigate: true } : { client: null, navigate: false };
    }

    const pure = { ICON, BADGE, PLAIN, hubPath, parsePush, notificationOptions, targetUrl, pickClient };
    if (typeof module !== 'undefined' && module.exports) { module.exports = pure; return; }
    if (!root || !root.registration || typeof root.addEventListener !== 'function') return;

    // ── the worker ─────────────────────────────────────────────────────────
    root.addEventListener('install', () => { root.skipWaiting(); });
    root.addEventListener('activate', (e) => { e.waitUntil(root.clients.claim()); });

    root.addEventListener('push', (e) => {
        const msg = parsePush(e.data ? e.data.text() : '');
        e.waitUntil(root.registration.showNotification(msg.title, notificationOptions(msg, ICON)));
    });

    root.addEventListener('notificationclick', (e) => {
        e.notification.close();
        const origin = root.location.origin;
        const url = targetUrl(e.notification.data, origin);
        e.waitUntil(root.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
            const pick = pickClient(list, url, origin);
            if (!pick.client) return root.clients.openWindow(url);
            if (!pick.navigate || typeof pick.client.navigate !== 'function') return pick.client.focus();
            return pick.client.navigate(url)
                .then((c) => (c || pick.client).focus())
                .catch(() => root.clients.openWindow(url));
        }));
    });

    // The browser replaced this device's subscription: hand the new one to the
    // hub (same-origin, so the session cookie goes with it), drop the old one.
    root.addEventListener('pushsubscriptionchange', (e) => {
        const opts = e.oldSubscription && e.oldSubscription.options;
        const post = (path, body) => fetch(path, { method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        e.waitUntil((e.newSubscription ? Promise.resolve(e.newSubscription)
            : (opts ? root.registration.pushManager.subscribe(opts) : Promise.resolve(null)))
            .then((sub) => sub ? post('/api/push/subscribe', sub.toJSON()) : null)
            .then(() => e.oldSubscription ? post('/api/push/unsubscribe', { endpoint: e.oldSubscription.endpoint }) : null)
            .catch(() => null));
    });
})(typeof self !== 'undefined' ? self : globalThis);
