// labvision_tests_logic.js (v10.2): the From LabVision drawer's Tests button
// and popup, pure parts: the choice rule (mirrors labvision_choice.clean and
// its words), the button's words, the popup's list (LabVision's tests plus the
// saved ones, so a saved test never vanishes), its filter and count, the line
// that says why LabVision's list is missing, and the drawer's words.
const L = require('../../static/js/labvision_tests_logic.js');

module.exports = function (t) {
    // ── the rule (labvision_choice.clean) ──────────────────────────────────
    t.eq(L.DEFAULT, ['D2887']);
    t.eq(L.MAX_TESTS, 20);
    t.eq(L.MAX_NAME, 80);
    t.eq(L.clean(['D2887 Ext.', ' D2887 ', '', 'd2887']), { tests: ['D2887', 'D2887 Ext.'], error: null });
    t.eq(L.clean([]), { tests: [], error: 'Choose at least one test.' });
    t.eq(L.clean(['  ']), { tests: [], error: 'Choose at least one test.' });
    t.eq(L.clean(Array.from({ length: 21 }, (_, i) => 'T' + i)).error, 'Choose 20 tests at most.');
    t.eq(L.clean(Array.from({ length: 20 }, (_, i) => 'T' + i)).error, null);
    t.eq(L.clean(['x'.repeat(81)]).error, "A test's name is 1 to 80 printable characters.");
    t.eq(L.clean(['x'.repeat(80)]).error, null);
    t.eq(L.clean(['D2887\nD86']).error, "A test's name is 1 to 80 printable characters.");
    t.eq(L.clean(['D 2887']).error, "A test's name is 1 to 80 printable characters.");
    t.eq(L.clean(['D2887', 5]).error, "A test's name is 1 to 80 printable characters.");
    t.eq(L.clean('D2887').error, 'tests must be a list of test names');
    t.eq(L.validName('D2887 Ext.'), true);
    t.eq(L.validName(' D2887'), false);
    t.eq(L.validName(''), false);
    t.eq(L.validName('a\tb'), false);
    // A to Z, letter case ignored, then as spelt (Python's sort key (casefold, name))
    t.eq(L.sortNames(['d86', 'D86', 'D2887 Ext.', 'D445', 'D2887']), ['D2887', 'D2887 Ext.', 'D445', 'D86', 'd86']);

    // ── the button ─────────────────────────────────────────────────────────
    t.eq(L.buttonText(['D2887']), 'Tests: D2887');
    t.eq(L.buttonText(['D2887', 'D86', 'D445']), 'Tests: 3 chosen');
    t.eq(L.buttonText(null), 'Tests');
    t.eq(L.buttonText([]), 'Tests');
    t.eq(L.buttonLabel(['D2887', 'D86'], 'GC-2'), 'LabVision tests for GC-2: D2887, D86. Change them');
    t.eq(L.buttonLabel(null, 'GC-2'), 'Choose the LabVision tests for GC-2');

    // ── the popup's list ───────────────────────────────────────────────────
    // the saved ones first (A to Z), then LabVision's others; a saved test LabVision
    // doesn't list is still there, marked when LabVision's list was read
    t.eq(L.pickerItems(['D2887', 'D445', 'D86', 'D2887 Ext.'], ['D86', 'D2887'], true), [
        { name: 'D2887', saved: true, listed: true },
        { name: 'D86', saved: true, listed: true },
        { name: 'D2887 Ext.', saved: false, listed: true },
        { name: 'D445', saved: false, listed: true },
    ]);
    t.eq(L.pickerItems(['D86'], ['Old test', 'D86'], true), [
        { name: 'D86', saved: true, listed: true },
        { name: 'Old test', saved: true, listed: false },
    ]);
    // LabVision's list wasn't read: nothing is marked missing
    t.eq(L.pickerItems(null, ['Old test'], false), [{ name: 'Old test', saved: true, listed: true }]);
    // junk from the answer never becomes a box
    t.eq(L.pickerItems(['D86', '', 7, null, 'D86', 'bad\nname'], [], true), [{ name: 'D86', saved: false, listed: true }]);
    t.eq(L.missingText({ listed: false }), "not in LabVision's list now");
    t.eq(L.missingText({ listed: true }), '');

    const items = L.pickerItems(['D2887', 'D2887 Ext.', 'D445', 'D86'], ['D2887'], true);
    t.eq(L.filterItems(items, 'ext').map(i => i.name), ['D2887 Ext.']);
    t.eq(L.filterItems(items, '  D28 ').map(i => i.name), ['D2887', 'D2887 Ext.']);
    t.eq(L.filterItems(items, '').length, 4);
    t.eq(L.showFind(10), false);
    t.eq(L.showFind(11), true);
    t.eq(L.noMatchText('zz'), 'No test matches "zz".');

    // the count under the list, and whether Save may go
    t.eq(L.choiceState([]), { ok: false, text: 'No test chosen', error: 'Choose at least one test.' });
    t.eq(L.choiceState(['D2887']), { ok: true, text: '1 test chosen', error: null });
    t.eq(L.choiceState(['D2887', 'D86']), { ok: true, text: '2 tests chosen', error: null });
    t.eq(L.choiceState(Array.from({ length: 21 }, (_, i) => 'T' + i)),
        { ok: false, text: '21 tests chosen', error: 'Choose 20 tests at most.' });
    t.eq(L.sameChoice(['D86', 'D2887'], ['D2887', 'D86']), true);
    t.eq(L.sameChoice(['D86'], ['d86']), false);
    t.eq(L.sameChoice(['D86', 'D2887'], ['D86', 'D86']), false);
    t.eq(L.sameChoice(['D86', 'D86'], ['D86', 'D2887']), false);
    t.eq(L.postBody(['D86', ' D2887']), { tests: ['D2887', 'D86'] });

    // ── why LabVision's list isn't there ──────────────────────────────────
    t.eq(L.noteText(null, null), 'Asking LabVision for its tests…');
    t.eq(L.noteText({ tests: ['D2887'], source: 'live' }, null), '');
    t.eq(L.noteText({ tests: [], source: 'live' }, null), 'LabVision listed no tests. The saved ones are below.');
    t.eq(L.noteText({ tests: [], source: 'unavailable', error: 'Sign in to LabVision to list all of its tests.',
                      sign_in: { reason: 'none', can_sign_in: true } }, null),
        "Sign in to LabVision in the From LabVision panel to list all of its tests. Until then only the saved ones are below.");
    t.eq(L.noteText({ tests: [], source: 'unavailable', error: "The LabVision address in Settings isn't where people sign in.",
                      sign_in: { reason: 'elsewhere', can_sign_in: false } }, null),
        "The LabVision address in Settings isn't where people sign in. Only the saved tests are below.");
    t.eq(L.noteText({ tests: [], source: 'unavailable', error: 'LabVision could not be reached.' }, null),
        'LabVision could not be reached. Only the saved tests are below.');
    t.eq(L.noteText({ tests: ['D86'], source: 'cached', error: 'LabVision could not be reached.' }, null),
        'LabVision could not be reached. This is its list from earlier.');
    t.eq(L.noteText(null, "The hub can't be reached (Failed to fetch)."),
        "The hub can't be reached (Failed to fetch). Only the saved tests are below.");
    t.eq(L.noteText({ error: 'boom' }, null), 'boom Only the saved tests are below.');
    t.eq(L.listRead({ tests: ['D86'], source: 'live' }), true);
    t.eq(L.listRead({ tests: ['D86'], source: 'cached', error: 'x' }), true);
    t.eq(L.listRead({ tests: [], source: 'unavailable', error: 'x' }), false);
    t.eq(L.listRead(null), false);

    // who chose them
    t.eq(L.savedText({ saved: false }, 'GC-1'), "GC-1 asks for D2887 until someone chooses its tests.");
    t.eq(L.savedText({ saved: true, by: 'Ryan C (10.0.0.5)', tests: ['D86'] }, 'GC-1'), 'Chosen for GC-1 by Ryan C.');
    t.eq(L.savedText({ saved: true, by: null, tests: ['D86'] }, 'GC-1'), 'Chosen for GC-1.');
    t.eq(L.byName('Ryan C (10.0.0.5)'), 'Ryan C');
    t.eq(L.byName('10.0.0.5'), '10.0.0.5');

    // ── the drawer ─────────────────────────────────────────────────────────
    t.eq(L.emptyListText(['D2887']), 'No samples with a D2887 test were logged that day.');
    t.eq(L.emptyListText(['API']), 'No samples with an API test were logged that day.');
    t.eq(L.emptyListText(['D2887', 'D86']), 'No samples with a D2887 or D86 test were logged that day.');
    t.eq(L.emptyListText(['API', 'D86']), 'No samples with an API or D86 test were logged that day.');
    t.eq(L.emptyListText(['A', 'B', 'C']), 'No samples with an A, B or C test were logged that day.');
    t.eq(L.emptyListText(['D2887', 'D86', 'D445']), 'No samples with a D2887, D86 or D445 test were logged that day.');
    t.eq(L.emptyListText(['A', 'B', 'C', 'D']), 'No samples with any of the 4 chosen tests were logged that day.');
    t.eq(L.emptyListText(null), 'No samples with a D2887 test were logged that day.');
    t.eq(L.emptyListText([]), 'No samples with a D2887 test were logged that day.');
    t.eq(L.savedLine('GC-1', ['D2887', 'D86']), 'Saved for GC-1: D2887, D86.');
    // a sample's chosen tests, shown when more than one test is chosen
    t.eq(L.sampleTests(['D2887', 'D86', 'D2887 Ext.'], ['D2887', 'D2887 Ext.']), 'D2887, D2887 Ext.');
    t.eq(L.sampleTests(['D2887', 'D86'], ['D2887']), '');
    t.eq(L.sampleTests(null, ['D2887', 'D86']), '');
    t.eq(L.sampleTests(['d2887'], ['D2887', 'D86']), 'd2887');

    // v10.5.1: compact saved line (>3 tests) and compact per-row test badges
    t.eq(L.savedLine('GC-1', ['D2887', 'D2887 Ext.', 'D86']), 'Saved for GC-1: D2887, D2887 Ext., D86.');
    t.eq(L.savedLine('GC-1', ['A', 'B', 'C', 'D']), 'Saved for GC-1: 4 tests.');
    t.eq(L.shortTestFamily('ASTM D2887/D86 - Distillation in Petroleum Products, 10% Recovery'), 'D2887/D86');
    t.eq(L.shortTestFamily('Distillation in Petroleum Products, IBP'), 'Distillation');
    t.eq(L.shortTestFamily('Distillation in Biodiesel, 90% recovery'), 'Biodiesel Dist');
    t.eq(L.shortTestFamily('90% Recovery'), 'Distillation');
    const astmCuts = [
        'ASTM D2887/D86 - Distillation in Petroleum Products',
        'ASTM D2887/D86 - Distillation in Petroleum Products, IBP',
        'ASTM D2887/D86 - Distillation in Petroleum Products, 10% Recovery',
        'ASTM D2887/D86 - Distillation in Petroleum Products, 50% Recovery',
        'ASTM D2887/D86 - Distillation in Petroleum Products, 90% Recovery',
        'ASTM D2887/D86 - Distillation in Petroleum Products, FBP',
    ];
    const sum = L.summarizeSampleTests(astmCuts, astmCuts.concat(['D2887']), []);
    t.eq(sum.badge, 'D2887/D86 (6)');
    t.eq(sum.title, astmCuts.join(', '));
    // Alias-matched sample summarizes cleanly even when raw test name is the non-ASTM alias
    const aliasSum = L.summarizeSampleTests(
        ['Distillation in Petroleum Products, IBP', 'Distillation in Petroleum Products, 90% Recovery'],
        ['ASTM D2887/D86 - Distillation in Petroleum Products, IBP'],
        ['Distillation in Petroleum Products, IBP', 'Distillation in Petroleum Products, 90% Recovery']
    );
    t.eq(aliasSum.badge, 'Distillation (2)');
    // Single chosen test without aliases keeps rows clutter-free
    t.eq(L.summarizeSampleTests(['D2887'], ['D2887'], []), { badge: '', title: 'D2887' });
};
