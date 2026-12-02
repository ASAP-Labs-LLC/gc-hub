/* Pure, DOM-free wording and rules for Admin · Server > Roll back (v9.0
   lane V, spec D18) — shared by the browser (window.GCRollback) and the
   Node tests. ``s`` is GET /api/admin/hub/rollback's answer: {current,
   target, reason, busy, blocked, sequences, pending, outcome, last_rollback,
   pid}. confirmMatches mirrors rollback_request.confirm_matches. */
(function (root) {
    'use strict';

    function core(v) {
        const s = String(v == null ? '' : v).trim().toLowerCase();
        return s.charAt(0) === 'v' ? s.slice(1) : s;
    }

    /** The typed version names the target: any case, with or without the v. */
    function confirmMatches(typed, target) {
        if (typeof typed !== 'string' || typeof target !== 'string') return false;
        const t = core(target);
        return t !== '' && core(typed) === t;
    }

    /** One line for what the updater did with the request. */
    function outcomeText(o) {
        if (!o) return '';
        const to = o.to || 'the previous version';
        if (o.state === 'accepted') {
            return `Rolling back: the hub restarts as ${to} within a minute. This page reconnects by itself.`;
        }
        if (o.state === 'refused') {
            return `The server's updater refused the rollback: ${o.why || 'no reason given'}. Nothing changed.`;
        }
        if (o.state === 'unanswered') {
            return "The server's updater didn't answer within a minute, so the request was withdrawn and " +
                'nothing changed. It may be installing an update (try again in a few minutes), or it is an ' +
                'older copy that cannot roll back (DEPLOY.md, "Roll back from the browser").';
        }
        return '';
    }

    /** A rollback the updater carried out in the last hour, in words. */
    function lastRollbackText(last) {
        if (!last || !last.to) return '';
        if (last.ok) return `Rolled back from ${last.from} to ${last.to} in the last hour.`;
        return `The last rollback, to ${last.to}, did not work: the server went back to ${last.from}. ` +
            'See updater.log on ASAPSV1.';
    }

    function accepted(s) {
        const o = s && s.outcome;
        return !!(o && o.state === 'accepted');
    }

    /** The button and the line beside it: {label, disabled, note, kind}. */
    function view(s) {
        if (!s) {
            return { label: 'Roll back…', disabled: true, kind: 'err',
                note: 'Could not ask the hub whether it can roll back. Reload the page to try again.' };
        }
        const label = s.target ? `Roll back to ${s.target}…` : 'Roll back…';
        if (accepted(s)) return { label, disabled: true, note: outcomeText(s.outcome), kind: 'ok' };
        if (s.pending) {
            return { label, disabled: true, kind: '',
                note: "Asked the server's updater. Waiting for its answer (up to a minute)…" };
        }
        const o = s.outcome && (s.outcome.state === 'refused' || s.outcome.state === 'unanswered')
            ? outcomeText(s.outcome) : '';
        if (!s.target) {
            return { label, disabled: true, note: o ? `${o} ${s.reason || ''}`.trim() : (s.reason || ''),
                kind: o ? 'err' : '' };
        }
        if (o) return { label, disabled: false, note: o, kind: 'err' };
        return { label, disabled: false, note: lastRollbackText(s.last_rollback), kind: '' };
    }

    const SEQUENCE_WORDS = {
        starting: (n) => `${n} is starting a sequence: it stops after the run in progress.`,
        running: (n) => `${n} is running a sequence: it stops after the run in progress.`,
        paused: (n) => `${n} has a paused sequence: it stays paused.`,
    };

    /** The inline confirmation: {intro, items, typeLabel, goLabel}. */
    function confirmText(s) {
        const items = [
            'Everyone using the hub is disconnected for about a minute; pages reconnect by themselves.',
            `${s.current} stays on the server but is held, so it won't install itself again. ` +
                'To go forward later, release a new version.',
        ];
        if (s.sequences === null || s.sequences === undefined) {
            items.push('Could not check whether a GC is running a sequence.');
        } else {
            for (const q of s.sequences) {
                const words = SEQUENCE_WORDS[q.state] || SEQUENCE_WORDS.running;
                items.push(words(q.name || q.instrument));
            }
        }
        return { intro: `Roll back the hub from ${s.current} to ${s.target}?`, items,
            typeLabel: `Type ${s.target} to confirm`, goLabel: `Roll back to ${s.target}` };
    }

    /** Background work a rollback would cut short: null, or {canForce,
        text, items} (a purge can't be forced, like Restart). */
    function busyPrompt(s) {
        const blocked = (s && s.blocked) || [];
        const busy = (s && s.busy) || [];
        if (blocked.length) {
            return { canForce: false, items: blocked,
                text: 'Roll back is not possible now. This cannot be overridden; try again when it has finished:' };
        }
        if (busy.length) {
            return { canForce: true, items: busy, text: 'The hub is busy. Rolling back now cuts this short:' };
        }
        return null;
    }

    /** The hub stopped answering while a rollback waits for the updater:
        expected (the updater stops it to switch), so the page waits. */
    function goneText(target) {
        return `The hub stopped answering, as it does while it rolls back to ${target || 'the previous version'}. ` +
            'This page reconnects by itself.';
    }

    /** After the updater took it: what to say once /healthz answers from
        a new process (``newVersion``). */
    function backText(oldVersion, target, newVersion) {
        const v = String(newVersion || '').trim();
        if (core(v) === core(target)) return `Back up on ${v}. Reloading…`;
        if (core(v) === core(oldVersion)) return `The hub came back on ${v}: the rollback did not take. Reloading…`;
        return `The hub is back on ${v}. Reloading…`;
    }

    const api = { confirmMatches, outcomeText, lastRollbackText, view, confirmText, busyPrompt, goneText,
        backText };
    root.GCRollback = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
