/* vetting_logic.js (v9 lane W; spec D19, §23): the Vetting page's pure parts
   (window.GCVetting; module.exports for tests/js/vetting_logic.test.js).

   While LEM isn't reading a GC, its new results wait for a person to approve
   them, a batch at a time (the results covered by one QC run). This module
   words each GC's line, a batch's QC and its cuts, the approval pop-up (a red
   warning and a tick when the QC failed or wasn't judged; the owner is the
   signed-in account), the comment rule (mirrors vetting.comment_problem) and
   the request body. No DOM; every string is shown with textContent. */
(function (root) {
    'use strict';

    const COMMENT_MIN = 3;
    const COMMENT_MAX = 500;
    const LEM_CHECK = 'LEM check';
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const DT_RE = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/;

    const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);

    /** Why ``text`` can't be an approval's explanation, or null (vetting.comment_problem). */
    function commentProblem(text) {
        const t = typeof text === 'string' ? text.trim() : '';
        if (t.length < COMMENT_MIN) return 'Write why these results can go out (' + COMMENT_MIN + ' to ' + COMMENT_MAX + ' characters).';
        if (t.length > COMMENT_MAX) return 'Keep the comment to ' + COMMENT_MAX + ' characters.';
        return null;
    }
    function commentCount(text) {
        return String(typeof text === 'string' ? text.trim().length : 0) + ' / ' + COMMENT_MAX;
    }

    /** An injection time (naive, the GC's clock) as "Dec 3 08:05". */
    function shortTime(dt) {
        const m = DT_RE.exec(String(dt || ''));
        return m ? MONTHS[Number(m[2]) - 1] + ' ' + Number(m[3]) + ' ' + m[4] + ':' + m[5] : '';
    }

    /** web_auth.actor() is '<name> (<address>)': the name. */
    function person(by) {
        const m = /^(.*\S)\s+\([^()]*\)$/.exec(String(by || '').trim());
        return m ? m[1] : String(by || '').trim();
    }

    function waitingText(n) {
        return n ? plural(n, 'result waits', 'results wait') : 'Nothing waits';
    }
    function pageTotal(n) {
        return n ? plural(n, 'result waits', 'results wait') + ' for approval.' : 'No results wait for approval.';
    }

    /** A GC's line: {tone, pill, text}. ``fmt(iso)`` shows a hub stamp. */
    function statusLine(g, fmt) {
        const n = Number(g && g.waiting) || 0;
        if (g && g.on) {
            const who = g.by && g.by !== LEM_CHECK ? ' (' + person(g.by) + ')' : '';
            const parts = ['Since ' + fmt(g.since), (g.reason || "LEM isn't reading this GC") + who];
            if (n) parts.push(waitingText(n));
            return { tone: 'held', pill: 'Vetting on', text: parts.join(' · ') };
        }
        return { tone: 'final', pill: 'Off', text: n
            ? 'Results go out as usual · ' + plural(n, 'result', 'results') + ' from before still wait'
            : 'LEM is reading it: results go out as usual' };
    }

    /** A batch's QC: {tone, label, reason}. */
    function qcSummary(qc) {
        if (!qc) return { tone: 'held', label: 'No QC before these results', reason: 'No QC run covers them: check each result.' };
        if (qc.outcome === 'pass') return { tone: 'final', label: 'QC passed', reason: '' };
        if (qc.outcome === 'fail') return { tone: 'error', label: 'QC failed', reason: String(qc.reason || '') };
        return { tone: 'held', label: 'QC not judged', reason: String(qc.reason || '') };
    }

    const num2 = (v) => (typeof v === 'number' && isFinite(v) ? v.toFixed(2) : null);

    /** The QC's cuts: [{name, value, limits, ok, verdict}]. */
    function cutRows(qc) {
        return ((qc && qc.cuts) || []).map(c => ({
            name: String(c.short || c.test || ''),
            value: num2(c.value) === null ? 'No value' : num2(c.value),
            limits: (num2(c.low) || '?') + '–' + (num2(c.high) || '?'),
            ok: !!c.ok, verdict: c.ok ? 'In' : 'Out' }));
    }
    function limitsNote(qc, fmt) {
        if (!qc || !qc.cuts || !qc.cuts.length || !qc.limits_source) return 'No limits from LEM to compare with.';
        if (qc.limits_source === 'verdict') return "Against LEM's limits as of " + fmt(qc.limits_fetched_at) + ", as the hub judged it.";
        return "Against LEM's last known limits, from " + fmt(qc.limits_fetched_at) + ".";
    }

    function batchTitle(b) {
        return b && b.qc ? 'QC ' + b.qc.lab_id + ' · ' + shortTime(b.qc.injection_dt) : 'Before any QC';
    }
    function batchMeta(b) {
        const n = (b && b.samples ? b.samples.length : 0);
        return plural(n, 'result', 'results') + ' · ' + (b && b.sequence ? b.sequence.name : 'run at ChemStation');
    }
    function kindLabel(kind) {
        return { qc: 'QC', blank: 'Blank', cal: 'Calibration', test: 'Test' }[kind] || '';
    }

    function _why(qc, problem) {
        if (!qc) return { warn: 'There is no QC before these results.', tick: 'there is no QC before them' };
        if (qc.outcome === 'fail') return { warn: 'The QC for these results failed', tick: 'the QC failed', reason: qc.reason };
        if (problem) return { warn: 'There is no valid QC before these results', tick: 'there is no valid QC before them',
                              reason: _lower(problem.text) };
        return { warn: "The QC for these results wasn't judged", tick: "the QC wasn't judged", reason: qc.reason };
    }

    const _lower = (t) => { const x = String(t || ''); return x.charAt(0).toLowerCase() + x.slice(1); };

    /** Why the batch's QC counts as no QC (review ruling 5), or ''. */
    function problemLine(b) {
        return b && b.qc_problem ? 'Counts as no QC: ' + String(b.qc_problem.text || '') : '';
    }

    /** The approval pop-up for ``ids`` of batch ``b`` on GC ``gc``. */
    function dialogModel(gc, b, ids, me) {
        const n = (ids || []).length;
        const s = qcSummary(b && b.qc);
        const needs = !!(b && b.needs_override);
        const why = needs ? _why(b.qc, b.qc_problem) : null;
        const warn = why ? (why.reason ? why.warn + ': ' + String(why.reason).replace(/\.$/, '') + '.' : why.warn)
            + ' Approve only what you have checked.' : null;
        const can = !!(me && me.can_approve);
        return {
            title: 'Approve ' + plural(n, 'result', 'results') + ' on ' + ((gc && (gc.name || gc.instrument_id)) || 'this GC'),
            qc: b && b.qc ? batchTitle(b) + ' · ' + s.label : s.label,
            warn,
            tick: why ? "I've checked these results although " + why.tick : null,
            owner: can ? 'Approving as ' + me.name + '. Your name, the time and your comment are kept with these results.' : null,
            blocked: can ? null : 'Approving needs your own account: sign out and sign in with it. Approvals are kept in your name.',
            needsOverride: needs,
            ok: 'Approve ' + plural(n, 'result', 'results'),
        };
    }

    function canConfirm(st) {
        return !!(st && st.canApprove && !commentProblem(st.comment) && (!st.needsOverride || st.ticked));
    }

    /** POST /api/vetting/approve's body. */
    function approveBody(ids, comment, ticked, needsOverride) {
        const body = { sample_ids: (ids || []).slice(), comment: String(comment || '').trim() };
        if (needsOverride && ticked) body.override_qc = true;
        return body;
    }

    /** The approval's answer in one line. */
    function answerText(status, body) {
        if (status === 200 && body) {
            const n = Number(body.approved) || 0;
            const out = Number(body.exported) || 0;
            if (out === n) return plural(n, 'result', 'results') + ' approved; ' + (n === 1 ? 'it goes' : 'they go') + ' out now.';
            if (!out) return plural(n, 'result', 'results') + ' approved. ' + (n === 1 ? 'It goes' : 'They go') + ' out once ' + (n === 1 ? 'it is' : 'they are') + ' released as backfill.';
            return plural(n, 'result', 'results') + ' approved; ' + out + ' ' + (out === 1 ? 'goes' : 'go') + ' out now, the rest once released as backfill.';
        }
        if (body && body.error) return String(body.error);
        return 'The hub answered HTTP ' + status + '.';
    }

    function sentBeforeText(sb) {
        const n = Number(sb && sb.total) || 0;
        if (!n) return '';
        const shown = (sb.samples || []).length;
        return plural(n, 'result', 'results') + ' went out after LEM stopped reading this GC, before vetting turned on'
            + (shown < n ? ' (the newest ' + shown + ' are listed)' : '') + '. '
            + (n === 1 ? 'It' : 'They') + " can't be pulled back.";
    }

    /** The GC's on/off control and its confirmation. */
    function toggleModel(g) {
        const name = (g && g.name) || 'this GC';
        const n = Number(g && g.waiting) || 0;
        if (g && g.on) {
            return { label: 'Turn vetting off', on: false, title: 'Turn vetting off for ' + name + '?',
                     text: 'New results of ' + name + ' go out without approval again.'
                         + (n ? ' The ' + plural(n, 'result', 'results') + ' waiting still need approval: turning vetting off approves nothing.' : ''),
                     input: null, ok: 'Turn off' };
        }
        return { label: 'Turn vetting on', on: true, title: 'Turn vetting on for ' + name + '?',
                 text: 'New results of ' + name + ' wait here for approval until vetting is turned off.',
                 input: 'Why? (for example: LEM module stopped)', ok: 'Turn on' };
    }

    const api = { COMMENT_MIN, COMMENT_MAX, commentProblem, commentCount, shortTime, person, waitingText,
                  pageTotal, statusLine, qcSummary, cutRows, limitsNote, batchTitle, batchMeta, kindLabel, problemLine,
                  dialogModel, canConfirm, approveBody, answerText, sentBeforeText, toggleModel };
    root.GCVetting = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
