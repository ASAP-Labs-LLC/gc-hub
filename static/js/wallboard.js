/* wallboard.js (v10.4.2): Lab Wallboard (/wallboard).

   Loads /api/instruments via GCShell.getJSON, mounts GCTray.mount per enabled
   GC (reused across redraws so tray rotation & timers stay intact), subscribes
   to GCLiveAdapter for real-time agent and ChemStation updates, ticks the
   header clock and card badges/stages every 1 s, refreshes instruments every
   15 s, and wires the Theme + Fullscreen toggles. Text-only DOM (no HTML sinks). */
(function () {
    'use strict';

    const S = window.GCShell;
    const WL = window.GCWallboardLogic;
    if (!S || !WL) return;

    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;

    document.body.classList.add('wb-mode');

    let instruments = [];
    const agents = {};           // iid -> merged live agent object
    const cards = new Map();     // iid -> DOM refs
    const samplers = new Map();  // iid -> mounted GCTray host div

    function chemstationMap() {
        if (window.GCLive && typeof window.GCLive.chemstation === 'function') {
            return window.GCLive.chemstation() || {};
        }
        return {};
    }

    function mergedInstrument(inst) {
        const a = agents[inst.id] || inst.agent || null;
        return Object.assign({}, inst, { agent: a });
    }

    function pillClassForTone(tone) {
        if (tone === 'run') return 'pill wb-state-pill run';
        if (tone === 'held') return 'pill wb-state-pill held';
        if (tone === 'error') return 'pill wb-state-pill error';
        return 'pill wb-state-pill';
    }

    function glyphForTone(tone, live) {
        if (!live) return 'error';
        if (tone === 'run') return 'working';
        if (tone === 'held') return 'held';
        if (tone === 'error') return 'error';
        return 'final';
    }

    function samplerFor(inst) {
        let host = samplers.get(inst.id);
        if (!host) {
            host = h('div', { className: 'wb-tray-host', 'data-testid': 'wallboard-tray', 'data-tray': inst.id });
            samplers.set(inst.id, host);
            if (window.GCTray && typeof window.GCTray.mount === 'function') {
                window.GCTray.mount(host, { iid: inst.id, name: inst.name });
            }
        }
        return host;
    }

    function buildCard(inst) {
        const runHref = '/instruments/' + enc(inst.id) + '/run';
        const stateGlyph = h('span', { className: 'glyph never', 'aria-hidden': 'true' });
        const stateLabel = h('span', { text: 'Loading…' });
        const statePill = h('span', { className: 'pill wb-state-pill', 'data-testid': 'wb-state-pill' }, stateGlyph, stateLabel);
        const qcPill = h('span', { className: 'pill wb-qc-pill', 'data-testid': 'wb-qc-pill', hidden: true });

        const promptText = h('span', { className: 'wb-prompt-text' });
        const prompt = h('div', { className: 'wb-prompt', 'data-testid': 'wb-prompt', role: 'alert', hidden: true },
            h('span', { className: 'wb-prompt-ic', 'aria-hidden': 'true', text: '!' }),
            promptText);

        const stagePhase = h('p', { className: 'wb-stage-phase', 'data-testid': 'wb-stage-text' });
        const stageTimer = h('p', { className: 'wb-stage-timer', 'data-testid': 'wb-stage-timer' });
        const stageSub = h('p', { className: 'wb-stage-sub', 'data-testid': 'wb-stage-sub', hidden: true });
        const stageFill = h('span', {});
        const stageBar = h('div', {
            className: 'wb-bar',
            role: 'progressbar',
            'aria-label': 'Current run progress',
            'aria-valuemin': 0,
            'aria-valuemax': 100,
            hidden: true,
        }, stageFill);
        const stageBox = h('div', { className: 'wb-stage', 'data-testid': 'wb-stage', hidden: true },
            h('div', { className: 'wb-stage-head' }, stagePhase, stageTimer),
            stageSub,
            stageBar);

        const factSeqDt = h('dt', { text: 'Sequence' });
        const factSeqDd = h('dd', { 'data-testid': 'wb-fact-seq' });
        const factNextDt = h('dt', { text: 'Next up' });
        const factNextDd = h('dd', { 'data-testid': 'wb-fact-next' });
        const factEtaDt = h('dt', { text: 'Est. finish' });
        const factEtaDd = h('dd', { 'data-testid': 'wb-fact-eta' });
        const facts = h('dl', { className: 'wb-facts', 'data-testid': 'wb-facts', hidden: true },
            factSeqDt, factSeqDd,
            factNextDt, factNextDd,
            factEtaDt, factEtaDd);

        const detail = h('p', { className: 'wb-detail', 'data-testid': 'wb-detail' });
        const statToday = h('b', { text: '0' });
        const statTodayLabel = document.createTextNode(' samples today');
        const statHeld = h('b', { text: '0' });
        const statHeldWrap = h('span', { className: 'wb-stat' }, statHeld, ' held');

        const trayWrap = h('div', { className: 'wb-tray-wrap' }, samplerFor(inst));
        const info = h('div', { className: 'wb-info' }, stageBox, facts, detail);

        const el = h('article', {
            className: 'card wb-card',
            'data-testid': 'wallboard-card',
            'data-instrument': inst.id,
            'data-tone': 'idle',
        },
            h('header', { className: 'wb-head' },
                h('h2', { className: 'wb-name' }, h('a', { href: runHref, text: inst.name || inst.id })),
                h('div', { className: 'wb-badges' }, statePill, qcPill)),
            prompt,
            h('div', { className: 'wb-card-body' }, trayWrap, info),
            h('footer', { className: 'wb-foot' },
                h('span', { className: 'wb-stat' }, statToday, statTodayLabel),
                statHeldWrap,
                h('span', { className: 'spacer' }),
                h('a', { className: 'link', href: runHref, text: 'Run page' })));

        const rec = {
            el, statePill, stateGlyph, stateLabel, qcPill,
            prompt, promptText,
            stageBox, stagePhase, stageTimer, stageSub, stageBar, stageFill,
            facts, factSeqDt, factSeqDd, factNextDt, factNextDd, factEtaDt, factEtaDd,
            detail, statToday, statTodayLabel, statHeld, statHeldWrap,
        };
        cards.set(inst.id, rec);
        return rec;
    }

    function setFactRow(dt, dd, value, mutedSuffix) {
        const show = !!value;
        dt.hidden = !show;
        dd.hidden = !show;
        if (!show) return false;
        if (mutedSuffix) {
            dd.replaceChildren(
                document.createTextNode(value),
                h('span', { className: 'wb-fact-muted', text: mutedSuffix }),
            );
        } else if (dd.textContent !== value || dd.childElementCount > 0) {
            dd.textContent = value;
        }
        return true;
    }

    function updateCard(inst, nowMs) {
        const rec = cards.get(inst.id);
        if (!rec) return;
        const merged = mergedInstrument(inst);
        const cs = chemstationMap()[inst.id] || null;
        const model = WL.cardModel(merged, cs, nowMs);
        const stage = model.stage;

        rec.el.dataset.tone = model.tone;
        rec.statePill.className = pillClassForTone(model.tone);
        rec.stateGlyph.className = 'glyph ' + glyphForTone(model.tone, model.live);
        if (rec.stateLabel.textContent !== model.badge) rec.stateLabel.textContent = model.badge;

        const showQc = !!(model.qcBadge && model.qcBadge.text !== model.badge);
        if (showQc) {
            rec.qcPill.hidden = false;
            rec.qcPill.className = 'pill wb-qc-pill' + (model.qcBadge.tone ? ' ' + model.qcBadge.tone : '');
            if (rec.qcPill.textContent !== model.qcBadge.text) rec.qcPill.textContent = model.qcBadge.text;
        } else {
            rec.qcPill.hidden = true;
            rec.qcPill.textContent = '';
        }

        if (model.promptWarning) {
            rec.prompt.hidden = false;
            if (rec.promptText.textContent !== model.promptWarning) rec.promptText.textContent = model.promptWarning;
        } else {
            rec.prompt.hidden = true;
            rec.promptText.textContent = '';
        }

        if (stage && stage.stage) {
            rec.stageBox.hidden = false;
            if (rec.stagePhase.textContent !== stage.stage) rec.stagePhase.textContent = stage.stage;
            const timerText = stage.timing || '';
            if (rec.stageTimer.textContent !== timerText) rec.stageTimer.textContent = timerText;
            rec.stageTimer.hidden = !timerText;
            if (stage.subtext) {
                rec.stageSub.hidden = false;
                if (rec.stageSub.textContent !== stage.subtext) rec.stageSub.textContent = stage.subtext;
            } else {
                rec.stageSub.hidden = true;
            }
            if (typeof stage.fraction === 'number') {
                const pct = Math.round(stage.fraction * 100);
                rec.stageBar.hidden = false;
                rec.stageFill.style.width = pct + '%';
                if (stage.phase) rec.stageFill.dataset.phase = stage.phase;
                else delete rec.stageFill.dataset.phase;
                rec.stageBar.setAttribute('aria-valuenow', String(pct));
            } else {
                rec.stageBar.hidden = true;
            }
        } else {
            rec.stageBox.hidden = true;
        }

        // Structured sequence & queue facts (never duplicates the stage box)
        const seq = model.seq;
        let seqLabel = '';
        let seqMuted = '';
        if (seq) {
            if (seq.line !== null && seq.total > 0) {
                seqLabel = 'Line ' + seq.line + ' of ' + seq.total;
                if (Number.isInteger(seq.remaining) && seq.remaining > 0) {
                    seqMuted = ' · ' + seq.remaining + ' left';
                }
            } else if (Number.isInteger(seq.remaining) && seq.remaining > 0) {
                seqLabel = seq.remaining + ' upcoming';
            } else if (seq.total > 0) {
                seqLabel = seq.total + ' run' + (seq.total === 1 ? '' : 's') + ' in table';
            }
        }
        const nextVal = seq ? (seq.nextText || (seq.lastRun ? 'Last run in sequence' : '')) : '';
        const r1 = setFactRow(rec.factSeqDt, rec.factSeqDd, seqLabel, seqMuted);
        const r2 = setFactRow(rec.factNextDt, rec.factNextDd, nextVal, '');
        const r3 = setFactRow(rec.factEtaDt, rec.factEtaDd, model.etaText || '', '');
        const hasFacts = r1 || r2 || r3;
        rec.facts.hidden = !hasFacts;

        // Show single-line fallback detail only when neither live stage nor sequence facts cover the card
        const showDetail = !stage && !hasFacts;
        rec.detail.hidden = !showDetail;
        if (showDetail) {
            const txt = model.idleDetail || model.detail || '';
            if (rec.detail.textContent !== txt) rec.detail.textContent = txt;
        }

        const todayCount = inst.today || 0;
        const heldCount = inst.held || 0;
        rec.statToday.textContent = String(todayCount);
        rec.statTodayLabel.nodeValue = todayCount === 1 ? ' sample today' : ' samples today';
        rec.statHeld.textContent = String(heldCount);
        rec.statHeldWrap.classList.toggle('is-warn', heldCount > 0);
    }

    function renderGrid() {
        const grid = $('wb-grid');
        const status = $('wb-status');
        if (!grid) return;
        const enabled = WL.enabledInstruments(instruments);
        grid.setAttribute('aria-busy', 'false');
        grid.dataset.count = String(enabled.length);
        if (!enabled.length) {
            grid.replaceChildren();
            if (status) {
                status.textContent = 'No enabled instruments configured yet.';
                status.hidden = false;
            }
            return;
        }
        if (status) status.hidden = true;

        const nowMs = Date.now();
        const nodes = [];
        for (const inst of enabled) {
            let rec = cards.get(inst.id);
            if (!rec) rec = buildCard(inst);
            updateCard(inst, nowMs);
            nodes.push(rec.el);
        }
        // Only reorder/replace DOM children when the enabled GC list changed
        const currentIds = Array.from(grid.children).map(el => el.dataset.instrument);
        const nextIds = enabled.map(i => i.id);
        if (currentIds.length !== nextIds.length || currentIds.some((id, idx) => id !== nextIds[idx])) {
            grid.replaceChildren(...nodes);
        }
    }

    function updateHeaderClockAndLive() {
        const nowMs = Date.now();
        const clock = $('wb-clock');
        if (clock) clock.textContent = WL.formatClock(nowMs);

        const dot = $('wb-live-dot');
        const text = $('wb-live-text');
        if (dot && text && window.GCLiveAdapter) {
            const st = window.GCLiveAdapter.status();
            if (st && st.connected) {
                dot.dataset.state = 'live';
                text.textContent = 'Live';
            } else if (st && st.error) {
                dot.dataset.state = 'error';
                text.textContent = 'Reconnecting…';
            } else {
                dot.dataset.state = 'connecting';
                text.textContent = 'Connecting…';
            }
        }
    }

    function tick() {
        updateHeaderClockAndLive();
        if (document.hidden) return;
        const nowMs = Date.now();
        for (const inst of WL.enabledInstruments(instruments)) {
            updateCard(inst, nowMs);
        }
    }

    let loading = false;
    async function loadInstruments(background) {
        if (loading) return;
        loading = true;
        try {
            const r = await S.getJSON('/api/instruments', background === true);
            if (r.status === 200 && r.body && Array.isArray(r.body.instruments)) {
                instruments = r.body.instruments;
                const readAt = Date.now();
                for (const inst of instruments) {
                    if (inst.agent) {
                        agents[inst.id] = Object.assign({}, agents[inst.id] || {}, inst.agent, { read_at: readAt });
                    }
                }
                renderGrid();
            } else if (!instruments.length) {
                const status = $('wb-status');
                if (status) {
                    status.textContent = (r.body && r.body.error) || ('Could not load instruments (HTTP ' + r.status + ').');
                    status.hidden = false;
                }
            }
        } catch (e) {
            if (!instruments.length) {
                const status = $('wb-status');
                if (status) {
                    status.textContent = "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').';
                    status.hidden = false;
                }
            }
        } finally {
            loading = false;
        }
    }

    let reloadTimer = null;
    function reloadSoon() {
        clearTimeout(reloadTimer);
        reloadTimer = setTimeout(() => loadInstruments(true), 300);
    }

    function onLive(update) {
        const readAt = Date.now();
        for (const a of (update && update.agents) || []) {
            const old = agents[a.instrument_id] || {};
            agents[a.instrument_id] = Object.assign({}, old, a, {
                state: a.status !== undefined ? a.status : old.state,
                read_at: typeof a.read_at === 'number' ? a.read_at : readAt,
            });
        }
        if (update && (update.reset || (update.instruments && update.instruments.length))) {
            reloadSoon();
        }
        tick();
    }

    // Theme toggle (wallboard hides the sidebar user menu)
    function syncThemeButton() {
        const btn = $('wb-theme');
        if (!btn || !window.GCTheme) return;
        const mode = window.GCTheme.get().mode;
        btn.textContent = mode === 'dark' ? 'Light' : 'Dark';
        btn.setAttribute('aria-label', mode === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');
    }

    const themeBtn = $('wb-theme');
    if (themeBtn) {
        if (!window.GCTheme) {
            themeBtn.hidden = true;
        } else {
            themeBtn.addEventListener('click', () => {
                const next = window.GCTheme.get().mode === 'dark' ? 'light' : 'dark';
                window.GCTheme.set(next);
                syncThemeButton();
            });
            document.addEventListener('gc:theme', syncThemeButton);
            syncThemeButton();
        }
    }

    // Fullscreen toggle
    function syncFullscreenButton() {
        const btn = $('wb-fullscreen');
        if (!btn) return;
        const active = !!document.fullscreenElement;
        btn.textContent = active ? 'Exit fullscreen' : 'Fullscreen';
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    }

    const fsBtn = $('wb-fullscreen');
    if (fsBtn) {
        if (!document.documentElement.requestFullscreen) {
            fsBtn.hidden = true;
        } else {
            fsBtn.addEventListener('click', () => {
                if (document.fullscreenElement) {
                    if (document.exitFullscreen) document.exitFullscreen().catch(() => {});
                } else {
                    document.documentElement.requestFullscreen().catch(() => {});
                }
            });
            document.addEventListener('fullscreenchange', syncFullscreenButton);
            syncFullscreenButton();
        }
    }

    if (window.GCLiveAdapter) {
        window.GCLiveAdapter.subscribe(onLive);
    }
    updateHeaderClockAndLive();
    loadInstruments(false);

    // 1 s clock & live stage/badge tick; 15 s background instruments refresh
    setInterval(tick, 1000);
    setInterval(() => { if (!document.hidden) loadInstruments(true); }, 15000);

    window.GCWallboard = { reload: () => loadInstruments(false), tick };
})();
