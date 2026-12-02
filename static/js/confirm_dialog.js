/* confirm_dialog.js (v9 lane U): GCConfirm.ask(opts) -> Promise<null | {typed, input, checked}>
   on the page's #confirm-dialog (templates/_confirm_dialog.html).
     opts.title, opts.text      the question and what happens (plain words)
     opts.ok                    the button's words ("OK")
     opts.danger                the button reads as a danger action
     opts.typed                 the GC's display name: OK waits until it is typed (any case,
                                GCRunSetupLogic.typedMatches: the routes' rule)
     opts.typedLabel            the field's label ("Type GC-2 to confirm")
     opts.input                 a label for a line of text (a reason, a name)
     opts.inputRequired         OK waits until the line holds something
     opts.check                 a label for a box OK waits on ("Someone is at the PC")
   null when cancelled (Cancel, Escape). Every string is set with textContent. */
(function (root) {
    'use strict';
    const $ = (id) => document.getElementById(id);

    function ask(opts) {
        const o = opts || {};
        const dlg = $('confirm-dialog');
        if (!dlg) return Promise.resolve(null);
        const RS = root.GCRunSetupLogic;
        return new Promise((resolve) => {
            const form = $('cf-form');
            const typed = $('cf-typed');
            const input = $('cf-input');
            const check = $('cf-check');
            const ok = $('cf-ok');
            const cancel = $('cf-cancel');
            $('cf-title').textContent = o.title || 'Are you sure?';
            $('cf-text').textContent = o.text || '';
            $('cf-typed-wrap').hidden = !o.typed;
            $('cf-typed-label').textContent = o.typedLabel || ('Type ' + (o.typed || '') + ' to confirm');
            typed.value = '';
            $('cf-input-wrap').hidden = !o.input;
            $('cf-input-label').textContent = o.input || '';
            input.value = o.inputValue || '';
            $('cf-check-wrap').hidden = !o.check;
            $('cf-check-label').textContent = o.check || '';
            check.checked = false;
            ok.textContent = o.ok || 'OK';
            ok.className = 'btn ' + (o.danger ? 'btn-danger' : 'btn-primary');

            function ready() {
                const t = !o.typed || (RS ? RS.typedMatches(typed.value, o.typed)
                    : typed.value.trim().toLowerCase() === String(o.typed).trim().toLowerCase());
                const i = !o.input || !o.inputRequired || input.value.trim() !== '';
                const c = !o.check || check.checked;
                ok.disabled = !(t && i && c);
            }
            let done = false;
            function finish(value) {
                if (done) return;
                done = true;
                form.removeEventListener('submit', onSubmit);
                cancel.removeEventListener('click', onCancel);
                dlg.removeEventListener('cancel', onCancel);
                typed.removeEventListener('input', ready);
                input.removeEventListener('input', ready);
                check.removeEventListener('change', ready);
                if (dlg.open) dlg.close();
                resolve(value);
            }
            function onSubmit(ev) {
                ev.preventDefault();
                ready();
                if (ok.disabled) return;
                finish({ typed: typed.value.trim(), input: input.value.trim(), checked: check.checked });
            }
            function onCancel(ev) { if (ev) ev.preventDefault(); finish(null); }
            form.addEventListener('submit', onSubmit);
            cancel.addEventListener('click', onCancel);
            dlg.addEventListener('cancel', onCancel);
            typed.addEventListener('input', ready);
            input.addEventListener('input', ready);
            check.addEventListener('change', ready);
            ready();
            if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', '');
            (o.typed ? typed : (o.input ? input : ok)).focus();
        });
    }

    root.GCConfirm = { ask };
})(window);
