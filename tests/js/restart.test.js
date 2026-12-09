// Restart button: labelling from POST /api/restart {dry_run:true}, and the
// "server has been replaced" check made while polling /healthz.
const { restartLabel, restartConfirmText, serverReplaced, switchOutcomeNotice, restartBusyPrompt, updateCheckView } = require('../../static/js/restart.js');

module.exports = (t) => {
    // The busy guard (v3.1): the dry run's busy/blocked lists.
    t.eq(restartBusyPrompt({ mode: 'restart', busy: [], blocked: [] }), null);
    t.eq(restartBusyPrompt(null), null);
    const busy = restartBusyPrompt({ busy: ['an admin job (import-history) is running'], blocked: [] });
    t.eq(busy.canForce, true);
    t.eq(busy.text.includes('- an admin job (import-history) is running'), true);
    t.eq(busy.text.includes('Restart anyway?'), true);
    const purge = restartBusyPrompt({ busy: ['a purge of gc1 is running'], blocked: ['a purge of gc1 is running'] });
    t.eq(purge.canForce, false);
    t.eq(purge.text.includes('cannot be overridden'), true);
    t.eq(purge.text.includes('Restart anyway'), false);

    t.eq(restartLabel({ mode: 'switch', tag: 'v1.4.0', pid: 1 }), 'Restart & install v1.4.0');
    t.eq(restartLabel({ mode: 'restart', tag: null, pid: 1 }), 'Restart');
    t.eq(restartLabel(null), 'Restart');
    t.eq(restartLabel({ mode: 'switch', tag: '' }), 'Restart');

    t.eq(restartConfirmText({ mode: 'switch', tag: 'v1.4.0' }).includes('v1.4.0'), true);
    t.eq(restartConfirmText({ mode: 'restart' }).includes('Restart the server'), true);

    // Only a healthy answer from a *different* process counts: the old one
    // keeps answering while it waits for the updater to stop it.
    t.eq(serverReplaced(100, { status: 'ok', pid: 100 }), false);
    t.eq(serverReplaced(100, { status: 'ok', pid: 200 }), true);
    t.eq(serverReplaced(100, null), false);
    t.eq(serverReplaced(100, { status: 'down', pid: 200 }), false);
    // Unknown old pid: any healthy answer after the old one went away.
    t.eq(serverReplaced(null, { status: 'ok', pid: 200 }), true);
    // A new version counts even if the OS reused the pid.
    t.eq(serverReplaced(100, { status: 'ok', pid: 100, version: 'v1.1.0' }, 'v1.0.0'), true);
    t.eq(serverReplaced(100, { status: 'ok', pid: 100, version: 'v1.0.0' }, 'v1.0.0'), false);

    // After a requested switch: did the new process actually run the tag?
    t.eq(switchOutcomeNotice('v1.1.0', 'v1.1.0'), null);
    t.eq(switchOutcomeNotice(null, 'v1.0.0'), null);
    t.eq(switchOutcomeNotice('v1.1.0', 'v1.0.0'),
        'Update was not installed — still on v1.0.0');
    // Same comparison as the updater's differs_from: trimmed, case-insensitive.
    t.eq(switchOutcomeNotice('v1.1.0', ' V1.1.0 '), null);

    // v10.3: Check for updates button view words
    t.eq(updateCheckView({ current: 'v10.2.0', staged: 'v10.2.1', latest: 'v10.2.1', update_available: true }), {
        text: 'v10.2.1 is staged and ready to install. Click Restart the hub… to switch now.',
        tone: 'ok',
        pollStaging: false,
    });
    t.eq(updateCheckView({ current: 'v10.2.1', staged: null, latest: 'v10.3.0', update_available: true }), {
        text: 'v10.3.0 is available on GitHub — waiting for ASAPSV1 to download and stage it (usually 1–5 min)…',
        tone: 'warn',
        pollStaging: true,
    });
    t.eq(updateCheckView({ current: 'v10.3.0', staged: null, latest: 'v10.3.0', update_available: false }), {
        text: 'Up to date (v10.3.0 is the latest release).',
        tone: 'ok',
        pollStaging: false,
    });
    t.eq(updateCheckView({ current: 'v10.3.0', staged: null, latest: null, update_available: false, error: 'could not reach GitHub' }), {
        text: 'Could not check GitHub (could not reach GitHub); no staged update is ready on ASAPSV1 yet.',
        tone: 'err',
        pollStaging: false,
    });
};
