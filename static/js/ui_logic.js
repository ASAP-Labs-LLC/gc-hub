// The v4.0 pages' pure logic (Instruments, one instrument, the setup guide,
// the shell): no DOM, node-tested (tests/js/ui_logic.test.js). Window global
// GCUi, module.exports for node. Everything a page shows from here is set
// with textContent by the caller.
(function (root) {
    'use strict';

    const LIVE_SECONDS = 90;           // live.LIVE_SECONDS: the hub's one rule (v4.0 lane E)
    const AGENT_ERROR_STATES = ['hub-unreachable', 'auth-error', 'config-error'];

    function parseMs(iso) {
        if (!iso || typeof iso !== 'string') return null;
        const ms = Date.parse(iso);
        return isNaN(ms) ? null : ms;
    }

    function relTime(iso, nowMs) {
        const at = parseMs(iso);
        if (at === null) return null;
        const s = Math.round((nowMs - at) / 1000);
        if (s < 5) return 'just now';
        if (s < 60) return s + ' s ago';
        const m = Math.floor(s / 60);
        if (m < 60) return m + ' min ago';
        const h = Math.floor(m / 60);
        if (h < 48) return h + ' h ago';
        return Math.floor(h / 24) + ' d ago';
    }

    const pad = (n) => String(n).padStart(2, '0');
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

    // "12:31" today, "Sep 29 12:31" otherwise (this browser's local time).
    function clockTime(iso, nowMs) {
        const at = parseMs(iso);
        if (at === null) return '';
        const d = new Date(at);
        const n = new Date(nowMs === undefined ? Date.now() : nowMs);
        const hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
        if (d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate()) return hm;
        return MONTHS[d.getMonth()] + ' ' + d.getDate() + ' ' + hm;
    }

    // web_auth.actor() is '<name> (<address>)': the name, or the address alone.
    function actorName(by) {
        if (!by || typeof by !== 'string') return null;
        const m = /^(.*\S)\s+\([^()]*\)$/.exec(by.trim());
        return m ? m[1] : by.trim();
    }

    function initials(name) {
        const words = String(name || '').trim().split(/\s+/).filter(Boolean);
        if (!words.length) return '?';
        return words.slice(0, 2).map(w => w[0].toUpperCase()).join('');
    }

    // Seconds since the agent checked in: the hub's age (`last_seen_age_s`)
    // plus the time since it was read (`read_at`, stamped by live.js); null
    // when the hub gave none.
    function agentAge(agent, nowMs) {
        const age = agent && agent.last_seen_age_s;
        if (typeof age !== 'number' || !isFinite(age)) return null;
        const at = agent.read_at;
        const extra = typeof at === 'number' && isFinite(at) ? Math.max(0, (nowMs - at) / 1000) : 0;
        return Math.round(age + extra);
    }

    // Agent status with its glyph (never by colour alone): Live / Last seen N
    // min ago / Never checked in; Paused and Reporting an error when live.
    // Live is the hub's rule (v4.0 lane E): its `live` flag, and still within
    // 90 s by its age; the browser's clock is never compared with last_seen.
    function agentStatus(agent, nowMs) {
        const at = parseMs(agent && agent.last_seen);
        if (at === null) return { glyph: 'never', label: 'Never checked in', since: null };
        const age = agentAge(agent, nowMs);
        const ago = age === null ? relTime(agent.last_seen, nowMs)
            : relTime(new Date(nowMs - age * 1000).toISOString(), nowMs);
        const since = 'checked in ' + ago;
        const live = agent.live === true && (age === null || age <= LIVE_SECONDS);
        if (!live) return { glyph: 'held', label: 'Last seen ' + ago, since };
        // `status` is GCLive's (the agent's own state), `state` is /api/agents'
        const state = agent.status || agent.state;
        if (state === 'paused') return { glyph: 'held', label: 'Paused', since };
        if (AGENT_ERROR_STATES.includes(state) || agent.last_error) {
            return { glyph: 'error', label: 'Reporting an error', since };
        }
        return { glyph: 'final', label: 'Live', since };
    }

    const SAMPLE_STATUS = {
        final: { glyph: 'final', text: 'Final' },
        received: { glyph: 'working', text: 'Processing' },
        awaiting_calibration: { glyph: 'held', text: 'Waiting for calibration' },
        pending_corrections: { glyph: 'held', text: 'Waiting for correction factors' },
        other_method: { glyph: 'held', text: 'Another method' },
        review_method: { glyph: 'held', text: 'Method to review' },
        raw_only: { glyph: 'held', text: 'Raw only' },
        error: { glyph: 'error', text: 'Error' },
        stopped: { glyph: 'held', text: 'Stopped run' },        // v9.5.1: never a blank or a result
        short_run: { glyph: 'held', text: 'Short run: not computed' },   // v9.5.2 review
    };
    function sampleStatus(status) {
        return Object.assign({}, SAMPLE_STATUS[status] || { glyph: 'held', text: String(status || 'Unknown') });
    }

    // One wording on every page: "5 of 8 done · Next: Wait for the agent to check in".
    function setupLabel(summary) {
        if (!summary) return '';
        if (summary.ready) return 'Ready';
        return summary.done + ' of ' + summary.total + ' done' +
            (summary.next_title ? ' · Next: ' + summary.next_title : '');
    }

    const STEP_BADGE = { done: 'Done', current: 'Now', waiting: 'Waiting', blocked: 'Blocked' };
    function stepBadge(status) { return STEP_BADGE[status] || ''; }

    // ── v9.2 (spec §25): one Setup per GC ─────────────────────────────────
    // The setup page (/setup?instrument=<id>) has three parts: 1 Results (the
    // eight setup_state steps), 2 Live status and alerts (run setup items 1, 2,
    // 3, 5, 6), 3 Run from the hub (4, the name match, 7–10; "Not available yet"
    // and never counted while remote control is locked). setupSummary is the one
    // summary every surface uses: the GC page's Setup card, the sidebar, the
    // Instruments cards and the run page's link.
    const STEP_KEYS = ['create', 'corrections', 'installer', 'checkin', 'calibration', 'method', 'go_live', 'first_result'];
    const LIVE_ITEMS = [
        { item: 1, key: 'log', title: "Read ChemStation's log" },
        { item: 2, key: 'found', title: "ChemStation's log found" },
        { item: 3, key: 'status', title: 'Status shows right' },
        { item: 5, key: 'qc', title: 'QC check paired with LEM' },
        { item: 6, key: 'alerts', title: 'Alerts set up' },
    ];
    const CONTROL_ITEMS = [
        { item: 4, key: 'tray', title: 'Tray and vials' },
        { item: 'name', key: 'name', title: "ChemStation's name for this GC matches the hub's" },
        { item: 7, key: 'week', title: 'A week of runs watched' },
        { item: 8, key: 'allowed', title: 'Allowed at the PC' },
        { item: 9, key: 'tried', title: 'Each control tried once' },
        { item: 10, key: 'on', title: 'Remote control on' },
    ];
    const PART_TITLES = { results: 'Results', live: 'Live status and alerts', control: 'Run from the hub' };
    const PART_SHORT = { results: 'Results', live: 'Live status', control: 'Run from the hub' };
    // part 3's one-line reason while it is locked (plain words: no DDE, no "bridge")
    const CONTROL_LOCKED = 'Starting runs from the hub stays off until it is proven safe: asking ChemStation ' +
        'for its status directly made it crash on GC-2 in testing.';

    function nameTitle(gc) { return "ChemStation's name for " + (gc || 'this GC') + " matches the hub's"; }

    /** One part-2/3 line's title (the name match names the GC). */
    function setupItemTitle(key, gc) {
        if (key === 'name') return nameTitle(gc);
        const all = LIVE_ITEMS.concat(CONTROL_ITEMS);
        const one = all.find(i => i.key === key);
        return one ? one.title : String(key);
    }

    /** v9.2 review (Ryan: "the steps are not very clear"): a line a person can act on
        now ('do'), one that ticks itself ('waits': nothing to click), one not needed on
        this GC ('na': never counted), or 'done'.
        From the run setup answer's view; `locked`: remote control is locked (item 1
        is then the "Read ChemStation's log" switch). */
    function setupItemState(key, view, done, locked) {
        if (done) return 'done';
        const v = view && typeof view === 'object' ? view : {};
        switch (key) {
        case 'log': return locked !== false && v.log === 'waiting' ? 'waits' : 'do';
        case 'found': case 'status': return 'waits';
        case 'qc':
            if (v.hub_only === true) return 'na';                   // LEM never reads this GC's results
            if (v.lem_set === true && v.lem_unreachable === true) return 'waits';
            if (v.lem_set !== true || v.qc_named !== true) return 'do';
            return Array.isArray(v.differs) && v.differs.length ? 'do' : 'waits';
        case 'name': return v.cs_name ? 'do' : 'waits';
        case 'allowed': return v.consent === true ? 'waits' : 'do';      // on at the PC: waits on the log
        default: return 'do';
        }
    }

    // the run setup rules' item numbers -> the page's lines (blocked_by)
    const KEY_OF_ITEM = { 1: 'log', 2: 'found', 3: 'status', 4: 'tray', 5: 'qc', 6: 'alerts',
                          7: 'week', 8: 'allowed', 9: 'tried', 10: 'on' };

    /** A run setup item number (the gate's control_item) -> its line's key, or null. */
    function setupKey(item) { return KEY_OF_ITEM[item] || null; }
    /** … -> its line's anchor on the setup page (#live-qc, #control-tried); none: the switch.
        Item 2 also needs the names to match: with the log found (`view`, the run setup
        answer's), what holds it is the name line in part 3. */
    function setupAnchor(item, view) {
        if (item === 2 && view && view.found === true && view.names_match !== true) return '#control-name';
        const key = setupKey(item);
        if (!key) return '#control-on';
        return (LIVE_ITEMS.some(i => i.key === key) ? '#live-' : '#control-') + key;
    }

    function partOf(key, items) {
        const counted = items.filter(i => i.state !== 'na');          // a line not needed isn't counted
        const done = counted.filter(i => i.done).length;
        const open = counted.filter(i => !i.done);
        const next = open.find(i => i.state === 'do' && !i.blocked_by) || open[0] || null;
        const waiting = !!next && next.state !== 'do';
        return { key, title: PART_TITLES[key], anchor: '#' + key, available: true, items,
                 done, total: counted.length, complete: !next, waiting,
                 line: next ? done + ' of ' + counted.length + ' done: ' + (waiting ? 'waiting for ' : '') + next.title : 'Done',
                 next: next ? { anchor: next.anchor, title: next.title, waiting } : null };
    }

    /** opts = {id, name, setup, runSetup, agent}: setup is GET /api/instruments/<id>/setup
        ({steps, summary}) or a list row's setup summary; runSetup is GET …/run-setup or a list
        row's run_setup brief ({items: [{item, done}], view, bridge_locked}); agent a list row's
        agent (part 2 opens once it has checked in, when no steps say so). ->
        {parts: [results, live, control], next: {part, anchor, title} | null, done, total, left,
         complete, line, long, href}; only available parts are counted. */
    function setupSummary(opts) {
        const o = opts || {};
        const gc = o.name || o.id || 'this GC';
        const setup = o.setup && typeof o.setup === 'object' ? o.setup : null;
        const sm = setup ? (setup.summary || setup) : null;
        const steps = setup && Array.isArray(setup.steps) ? setup.steps : null;

        // 1 Results
        let p1;
        if (!sm || typeof sm.total !== 'number') {
            p1 = { key: 'results', title: PART_TITLES.results, anchor: '#results', available: false, items: [],
                   done: 0, total: 0, complete: false, line: 'Checking…', next: null };
        } else {
            const cur = steps ? (steps.find(s => s.status === 'current') || steps.find(s => s.status !== 'done')) : null;
            const key = cur ? cur.key : STEP_KEYS[(sm.step || 0) - 1];
            const title = cur ? cur.title : sm.next_title;
            p1 = { key: 'results', title: PART_TITLES.results, anchor: '#results', available: true, items: [],
                   done: sm.done || 0, total: sm.total, complete: !!sm.ready,
                   line: sm.ready ? 'Done' : 'Step ' + (cur ? cur.n : sm.step) + ' of ' + sm.total + (title ? ': ' + title : ''),
                   next: sm.ready ? null : { anchor: key ? '#step-' + key : '#results', title: title || 'Results', waiting: false } };
        }

        // 2 Live status and alerts; 3 Run from the hub
        const rs = o.runSetup && typeof o.runSetup === 'object' && Array.isArray(o.runSetup.items) ? o.runSetup : null;
        const checkin = steps ? steps.find(s => s.key === 'checkin') : null;
        const agentIn = checkin ? checkin.status === 'done' : !!(o.agent && o.agent.last_seen);
        const view = rs && rs.view && typeof rs.view === 'object' ? rs.view : {};
        const doneOf = (n) => !!(rs && rs.items.find(i => i.item === n && i.done === true));
        const locked = !rs || !!rs.bridge_locked;
        // v9.4 (spec §27), v9.5 (§28): part 3 opens once the GC Hub macro runs on the GC's
        // PC (the hub's control_locked, plain words, null when open; control_lock adds the
        // Help page's entry); an older hub has none, so DDE's lock keeps it closed as before
        const ctlHub = !!rs && Object.prototype.hasOwnProperty.call(rs, 'control_locked');
        const ctlLock = !rs ? true : (ctlHub ? rs.control_locked : rs.bridge_locked);
        const shown = (spec, prefix, n) => {
            let done;
            if (spec.key === 'found') done = view.found === true;
            else if (spec.key === 'status') done = view.reads === true;
            else if (spec.key === 'name') done = view.names_match === true;
            else done = doneOf(spec.item);
            const title = spec.key === 'name' ? nameTitle(gc) : spec.title;
            const rule = rs && typeof spec.item === 'number' ? rs.items.find(i => i.item === spec.item) : null;
            return { item: spec.item, key: spec.key, n, title, done, state: setupItemState(spec.key, view, done, locked),
                     blocked_by: rule && Number.isInteger(rule.blocked_by) ? (KEY_OF_ITEM[rule.blocked_by] || null) : null,
                     anchor: '#' + prefix + '-' + spec.key };
        };
        const liveItems = LIVE_ITEMS.map((s, i) => shown(s, 'live', i + 1));
        const controlItems = CONTROL_ITEMS.map((s, i) => shown(s, 'control', i + 1));
        // a blocker the page shows done (the log found, names aside) no longer blocks
        const all = liveItems.concat(controlItems);
        for (const it of all) {
            const by = it.blocked_by ? all.find(x => x.key === it.blocked_by) : null;
            if (it.done || !by || by.done) it.blocked_by = null;
        }
        let p2;
        if (!agentIn) {
            p2 = { key: 'live', title: PART_TITLES.live, anchor: '#live', available: false, items: liveItems,
                   done: 0, total: 0, complete: false, line: 'After the agent checks in (part 1)', next: null };
        } else if (!rs) {
            p2 = { key: 'live', title: PART_TITLES.live, anchor: '#live', available: false, items: liveItems,
                   done: 0, total: 0, complete: false, line: 'Checking…', next: null };
        } else {
            p2 = partOf('live', liveItems);
        }
        let p3;
        if (ctlLock || !agentIn) {
            const why = ctlHub && typeof ctlLock === 'string' && ctlLock ? ctlLock : CONTROL_LOCKED;
            const lk = ctlLock && rs && rs.control_lock && typeof rs.control_lock === 'object' ? rs.control_lock : null;
            const help = lk && typeof lk.help === 'string' && /^\/help#lock-[a-z-]{1,40}$/.test(lk.help) ? lk.help : null;
            p3 = { key: 'control', title: PART_TITLES.control, anchor: '#control', available: false, items: controlItems,
                   done: 0, total: 0, complete: false, line: 'Not available yet', next: null,
                   reason: ctlLock ? why : 'After the agent checks in (part 1)', help };
        } else {
            p3 = Object.assign(partOf('control', controlItems), { reason: '', help: null });
        }

        const parts = [p1, p2, p3];
        const open = parts.filter(p => p.available && !p.complete);
        const first = open[0] || null;
        const done = parts.reduce((a, p) => a + (p.available ? p.done : 0), 0);
        const total = parts.reduce((a, p) => a + (p.available ? p.total : 0), 0);
        const left = total - done;
        const next = first && first.next ? { part: first.key, anchor: first.next.anchor, title: first.next.title,
                                             waiting: first.next.waiting === true } : null;
        const line = first ? PART_SHORT[first.key] + ': ' + (first.total - first.done) + ' left' : 'Done';
        const base = '/setup?instrument=' + encodeURIComponent(o.id || '');
        return { parts, next, done, total, left, complete: !first, line,
                 long: next ? line + (next.waiting ? ' · Waiting for ' : ' · Next: ') + next.title : line,
                 href: base + (next ? next.anchor : '') };
    }

    // The sidebar's Setup item names the GC and what's left ("GC-2 · Live status: 3
    // left"): every enabled instrument with something available left, the one being
    // viewed (`preferId`) first, then the fewest left (then by id); null when none.
    function setupNav(instruments, preferId) {
        const open = (instruments || []).filter(i => i && i.enabled)
            .map(i => ({ i, sm: setupSummary({ id: i.id, name: i.name || i.id, setup: i.setup, runSetup: i.run_setup, agent: i.agent }) }))
            .filter(x => x.i.setup && !x.sm.complete)
            .sort((a, b) => ((b.i.id === preferId) - (a.i.id === preferId)) || (a.sm.left - b.sm.left) ||
                (a.i.id < b.i.id ? -1 : a.i.id > b.i.id ? 1 : 0));
        if (!open.length) return null;
        const name = (x) => x.i.name || x.i.id;
        return { instrument_id: open[0].i.id, href: open[0].sm.href, summary: open[0].sm,
                 text: name(open[0]) + ' · ' + open[0].sm.line,
                 title: 'Setup: ' + open.map(x => name(x) + ' · ' + x.sm.long).join('; ') };
    }

    // ── the Activity feed ──────────────────────────────────────────────────
    const ACTIVITY_KINDS = ['created', 'installer', 'token_revoked', 'calibration_cdf', 'calibration_saved',
        'corrections_saved', 'method_mapped', 'export_path', 'export_adopted', 'live_since',
        'sample_received', 'report', 'export_written', 'agent_seen'];

    const ICONS = {
        created: 'plus', installer: 'download', token_revoked: 'key', calibration_cdf: 'target',
        calibration_saved: 'target', corrections_saved: 'thermo', method_mapped: 'flask',
        export_path: 'file', export_adopted: 'file', live_since: 'play', sample_received: 'inbox',
        report: 'doc', export_written: 'check', agent_seen: 'signal',
    };
    function activityIcon(kind) { return ICONS[kind] || 'dot'; }

    // [{text, strong?}] segments; the page sets each with textContent.
    function activityText(e) {
        const d = e.detail || {};
        const inst = { text: e.instrument_name || e.instrument_id || '?', strong: true };
        const who = { text: actorName(e.by) || 'The hub' };
        const T = (text) => ({ text });
        const S = (text) => ({ text: String(text), strong: true });
        switch (e.kind) {
            case 'created': return [who, T(' added '), inst];
            case 'installer': return [who, T(' downloaded the '), inst, T(' installer')];
            case 'token_revoked': return [who, T(' revoked the '), inst, T(' agent key')];
            case 'calibration_cdf': return [who, T(' chose the '), inst, T(' calibration run' + (d.file ? ' · ' + d.file : ''))];
            case 'calibration_saved': return [who, T(' saved the '), inst, T(' calibration' + (d.assigned !== undefined ? ' · ' + d.assigned + ' peaks' : ''))];
            case 'corrections_saved': return [who, T(' saved '), inst, T(' correction factors' + (d.changed !== undefined ? ' (' + d.changed + ' changed)' : ''))];
            case 'method_mapped':
                return d.hub_method
                    ? [who, T(' mapped '), S(d.method || '?'), T(' on '), inst, T(' to ' + d.hub_method)]
                    : [who, T(' unmapped '), S(d.method || '?'), T(' on '), inst];
            case 'export_path': return [who, T(' set the '), inst, T(' results file')];
            case 'export_adopted': return [who, T(' adopted the '), inst, T(' results file')];
            case 'live_since':
                return d.live_since
                    ? [who, T(' set '), inst, T(' live from ' + String(d.live_since).slice(0, 16))]
                    : [who, T(' took '), inst, T(' off live')];
            case 'sample_received': return [inst, T(' sent '), S(e.lab_id || '?')];
            case 'report':
                return d.report_kind === 'qbench'
                    ? [who, T(' uploaded the '), S(e.lab_id || '?'), T(' report to QBench')]
                    : [who, T(' downloaded the '), S(e.lab_id || '?'), T(' report')];
            case 'export_written': return [S(e.lab_id || '?'), T(' · Written to results CSV ('), inst, T(')')];
            case 'agent_seen': return [inst, T(' agent checked in')];
            case 'purge': return [who, T(' purged '), S(d.samples !== undefined ? d.samples : '?'),
                T(' samples of '), inst, T(d.scope === 'backfill' ? ' (imported history)' : '')];
            case 'cs_settings_saved':           // v9.5: the GC Hub macro's install switch, said plainly
                if (d.macro_install_allowed === true) return [who, T(' allowed installing the GC Hub macro on '), inst];
                if (d.macro_install_allowed === false) return [who, T(' turned off installing the GC Hub macro on '), inst];
                return [who, T(' saved '), inst, T(' ChemStation settings')];
            default: return [inst, T(' · ' + String(e.kind || 'activity'))];
        }
    }

    // Merge a fresh answer into what the page shows: keys not shown before
    // (or shown with another time, like an agent's check-in) are "added" and
    // go to the top; newest first; at most `max`.
    function mergeActivity(existing, incoming, max) {
        const byKey = new Map((existing || []).map(e => [e.key, e]));
        const added = [];
        for (const e of incoming || []) {
            const old = byKey.get(e.key);
            if (!old || old.at !== e.at) added.push(e.key);
            byKey.set(e.key, e);
        }
        const list = Array.from(byKey.values()).sort((a, b) => (parseMs(b.at) || 0) - (parseMs(a.at) || 0));
        return { list: list.slice(0, max || 50), added };
    }

    // ── the admin password, kept in a closure for `ttlMs` (never storage) ──
    function makeAdminGate(opts) {
        const ttl = (opts && opts.ttlMs) || 15 * 60 * 1000;
        const now = (opts && opts.now) || (() => Date.now());
        let secret = null;
        let until = 0;
        return {
            get() {
                if (secret !== null && now() > until) { secret = null; until = 0; }
                return secret;
            },
            set(pw) { secret = String(pw); until = now() + ttl; },
            clear() { secret = null; until = 0; },
            remainingMs() { return secret === null ? 0 : Math.max(0, until - now()); },
            toJSON() { return {}; },
        };
    }

    // ── recents "on this computer" (localStorage, via the shell) ───────────
    const SAFE_HREF = /^\/(?![\/\\])[^\s\\]*$/;
    function recentClean(list) {
        return (Array.isArray(list) ? list : []).filter(r => r && typeof r === 'object' &&
            typeof r.href === 'string' && SAFE_HREF.test(r.href) && typeof r.label === 'string');
    }
    function recentAdd(list, item, max, atMs) {
        const rest = recentClean(list).filter(r => r.href !== item.href);
        return [{ href: item.href, label: String(item.label || item.href).slice(0, 60), at: atMs }]
            .concat(rest).slice(0, max || 6);
    }

    // v5.0: System (follow the OS's prefers-color-scheme, live), Light or
    // Dark; anyone who hasn't chosen (or junk in storage) gets System.
    const THEME_CHOICES = ['system', 'light', 'dark'];
    function themeChoice(stored) {
        return THEME_CHOICES.includes(stored) ? stored : 'system';
    }
    function resolveTheme(pref, prefersDark) {
        const choice = themeChoice(pref);
        if (choice === 'system') return prefersDark ? 'dark' : 'light';
        return choice;
    }

    // ── the 5 s fallback poll when live.js is absent ───────────────────────
    function diffSummaries(prevMap, list) {
        const map = {};
        const changed = [];
        for (const i of list || []) {
            const copy = Object.assign({}, i);
            delete copy.agent;             // heartbeats arrive as agent updates
            const sig = JSON.stringify(copy);
            map[i.id] = sig;
            if (!prevMap || prevMap[i.id] !== sig) changed.push(i.id);
        }
        return { map, changed };
    }

    function agentsFromStatus(rows) {
        return (Array.isArray(rows) ? rows : []).map(a => ({
            instrument_id: a.instrument_id, last_seen: a.last_seen || null, version: a.version || null,
            host: a.host || null, status: a.state || null,
        }));
    }

    // ── "Go live now": the hub's clock, never the browser's ────────────────
    const LOCAL_TS = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$/;
    function parseLocal(text) {
        const m = LOCAL_TS.exec(String(text || ''));
        return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null;
    }
    function formatLocal(ms) {
        const d = new Date(ms);
        return d.getUTCFullYear() + '-' + pad(d.getUTCMonth() + 1) + '-' + pad(d.getUTCDate()) + ' ' +
            pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes()) + ':' + pad(d.getUTCSeconds());
    }
    // hubLocalNow: the hub's local time when the page loaded (loadedAtMs, the
    // browser's clock then); skewSeconds: the GC PC's clock minus the hub's, when
    // an agent has reported it. live_since is the GC's clock, so that is used
    // when known. -> {value, basis: gc|hub, text} or null.
    function goLiveTime(hubLocalNow, loadedAtMs, nowMs, skewSeconds) {
        const base = parseLocal(hubLocalNow);
        if (base === null) return null;
        const hubNow = base + Math.max(0, nowMs - loadedAtMs);
        const known = typeof skewSeconds === 'number' && isFinite(skewSeconds);
        const value = formatLocal(hubNow + (known ? skewSeconds * 1000 : 0));
        return {
            value, basis: known ? 'gc' : 'hub',
            text: known ? value.slice(0, 16) + " by the GC's clock"
                : value.slice(0, 16) + " by the hub's clock (the GC's clock is unknown until its agent checks in)",
        };
    }

    function liveSinceState(liveSince, hubLocalNow) {
        if (!liveSince) return { live: false, text: 'Not live' };
        const at = String(liveSince).slice(0, 16);
        if (hubLocalNow && String(liveSince) > String(hubLocalNow)) return { live: false, text: 'Waiting until ' + at };
        return { live: true, text: 'Live since ' + at };
    }

    // Ids the hub's page addresses use: such an instrument has no page of its
    // own (v6.0.0: the classic Instruments page that could open it is gone).
    const RESERVED_IDS = ['activity', 'classic', 'new', 'setup'];
    const UNREACHABLE_IDS = ['activity', 'classic'];
    function instrumentHref(id) {
        if (UNREACHABLE_IDS.includes(id)) return '/instruments';
        return '/instruments/' + encodeURIComponent(id);
    }

    function activitySample(e) {
        if (!e || e.sample_id === null || e.sample_id === undefined) return null;
        return { href: '/samples/' + encodeURIComponent(e.sample_id),
                 injected: e.injection_dt ? 'injected ' + String(e.injection_dt).slice(0, 16) : null };
    }

    function lemTitle(answer, uid) {
        if (!uid) return null;
        const list = answer && Array.isArray(answer.machines) ? answer.machines : [];
        const m = list.find(x => x && x.uid === uid);
        return m && typeof m.title === 'string' && m.title ? m.title : uid;
    }

    const api = {
        LIVE_SECONDS, ACTIVITY_KINDS, relTime, clockTime, actorName, initials, agentStatus, agentAge,
        sampleStatus,
        setupLabel, stepBadge, setupNav, setupSummary, setupItemTitle, setupItemState, setupKey, setupAnchor, LIVE_ITEMS, CONTROL_ITEMS, CONTROL_LOCKED, activityText, activityIcon, mergeActivity, makeAdminGate,
        recentAdd, recentClean, resolveTheme, themeChoice, THEME_CHOICES, diffSummaries, agentsFromStatus, lemTitle,
        goLiveTime, liveSinceState, RESERVED_IDS, instrumentHref, activitySample,
    };
    root.GCUi = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
