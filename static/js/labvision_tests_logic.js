// labvision_tests_logic.js (v10.2): the From LabVision drawer's Tests button
// and popup, pure parts. Everything here has a test in
// tests/js/labvision_tests_logic.test.js; the DOM wiring lives in
// sequence_builder.js. The choice rule mirrors labvision_choice.py on the hub
// (trim, drop empties, printable 1..80, case-fold unique, A to Z); a GC that
// never chose gets DEFAULT, and the server keeps the choice until the person
// changes it (settings_kv["labvision_tests:<iid>"]).
(function (root) {
    'use strict';

    const DEFAULT = ['D2887'];
    const MAX_TESTS = 20;
    const MAX_NAME = 80;

    const ERR_EMPTY = 'Choose at least one test.';
    const ERR_TOO_MANY = 'Choose ' + MAX_TESTS + ' tests at most.';
    const ERR_NAME = "A test's name is 1 to 80 printable characters.";
    const ERR_NOT_A_LIST = 'tests must be a list of test names';

    // True when s is 1..MAX_NAME printable characters with no leading or
    // trailing space and no tab or newline inside (0x20..0x7E only).
    function validName(s) {
        if (typeof s !== 'string' || s.length === 0 || s.length > MAX_NAME) { return false; }
        if (s !== s.trim()) { return false; }
        for (const ch of s) {
            const c = ch.codePointAt(0);
            if (c < 0x20 || c > 0x7E) { return false; }
        }
        return true;
    }

    // A to Z, letter case ignored, then as spelt (Python's sorted key
    // (casefold, name)): "d86" sorts before "D86" because the lowercase
    // spelling wins the tie-break, exactly like sorted() in Python.
    function cmpNames(a, b) {
        const ka = a.toLowerCase();
        const kb = b.toLowerCase();
        if (ka < kb) { return -1; }
        if (ka > kb) { return 1; }
        if (a < b) { return -1; }
        return a > b ? 1 : 0;
    }

    function sortNames(names) {
        return names.slice().sort(cmpNames);
    }

    // {tests: [...sorted], error: null} when the list is a valid choice,
    // else {tests: [], error: <plain words>}. Mirrors labvision_choice.clean:
    // each name is trimmed, empties drop out, each must be validName, a name
    // once per case-folded spelling, then A to Z.
    function clean(list) {
        if (!Array.isArray(list)) { return { tests: [], error: ERR_NOT_A_LIST }; }
        const seen = new Set();
        const out = [];
        for (const item of list) {
            if (typeof item !== 'string') { return { tests: [], error: ERR_NAME }; }
            const name = item.trim();
            if (name === '') { continue; }
            if (!validName(name)) { return { tests: [], error: ERR_NAME }; }
            const key = name.toLowerCase();
            if (seen.has(key)) { continue; }
            seen.add(key);
            out.push(name);
        }
        if (out.length === 0) { return { tests: [], error: ERR_EMPTY }; }
        if (out.length > MAX_TESTS) { return { tests: [], error: ERR_TOO_MANY }; }
        return { tests: sortNames(out), error: null };
    }

    // The button's words. tests is the choice for the drawer's GC (a list),
    // or null when the page has not loaded it yet, or [] when it failed to.
    function buttonText(tests) {
        if (!Array.isArray(tests) || tests.length === 0) { return 'Tests'; }
        if (tests.length === 1) { return 'Tests: ' + tests[0]; }
        return 'Tests: ' + tests.length + ' chosen';
    }

    // The button's accessible label: says what is chosen and that it changes.
    function buttonLabel(tests, iid) {
        const gc = iid ? ' for ' + iid : '';
        if (!Array.isArray(tests) || tests.length === 0) {
            return 'Choose the LabVision tests' + gc;
        }
        return 'LabVision tests' + gc + ': ' + tests.join(', ') + '. Change them';
    }

    // The popup's list: one {name, saved, listed} box per name — the saved
    // choices first (A to Z), then LabVision's others in its own order, so a
    // saved test never vanishes even when LabVision's current list no longer
    // offers it. listed=false means the name isn't in LabVision's list now;
    // when LabVision's list wasn't read (listed_ok false), nothing is marked
    // missing. Junk in the answer (empty names, non-strings, duplicates,
    // names with a tab or newline) never becomes a box.
    // The popup's list: one {name, saved, listed} box per name — the saved
    // choices first (A to Z), then LabVision's others in LabVision's own
    // order, so a saved test never vanishes even when LabVision's current
    // list no longer offers it. listed=false means the name isn't in
    // LabVision's list now; when LabVision's list wasn't read (listed_ok
    // false), nothing is marked missing. Junk in the answer (empty names,
    // non-strings, duplicates, names with a tab or newline) never becomes a
    // box.
    function pickerItems(available, saved, listed_ok) {
        const avail = [];
        const availSet = new Set();
        for (const n of available || []) {
            if (typeof n !== 'string') { continue; }
            const name = n.trim();
            if (name === '' || !validName(name) || availSet.has(name)) { continue; }
            availSet.add(name);
            avail.push(name);
        }
        const savedSet = new Set();
        for (const n of saved || []) {
            if (typeof n === 'string' && n !== '') { savedSet.add(n); }
        }
        const out = [];
        for (const n of sortNames(Array.from(savedSet))) {
            out.push({ name: n, saved: true, listed: listed_ok ? availSet.has(n) : true });
        }
        const rest = avail.filter(n => !savedSet.has(n));
        for (const n of sortNames(rest)) {
            out.push({ name: n, saved: false, listed: listed_ok ? availSet.has(n) : true });
        }
        return out;
    }

    // The mark a box shows when its test isn't in LabVision's list now.
    function missingText(item) {
        if (item && item.listed === false) { return "not in LabVision's list now"; }
        return '';
    }

    // The popup's filter: keep the boxes whose name contains the query
    // (case folded, spaces collapsed). An empty query keeps everything.
    function filterItems(items, query) {
        if (!query) { return items.slice(); }
        const q = query.toLowerCase().trim().replace(/\s+/g, ' ');
        return items.filter(it => it.name.toLowerCase().indexOf(q) !== -1);
    }

    // Whether the popup shows its find box (more than ten boxes worth).
    function showFind(count) {
        return count > 10;
    }

    function noMatchText(query) {
        return 'No test matches "' + query + '".';
    }

    // The count under the list, and whether Save may go.
    function choiceState(tests) {
        const n = (tests || []).length;
        if (n === 0) { return { ok: false, text: 'No test chosen', error: ERR_EMPTY }; }
        if (n > MAX_TESTS) { return { ok: false, text: n + ' tests chosen', error: ERR_TOO_MANY }; }
        return { ok: true, text: n + (n === 1 ? ' test' : ' tests') + ' chosen', error: null };
    }

    // True when the popup's choice is the saved one: the same names, each
    // spelled the same (order and case both matter).
    function sameChoice(a, b) {
        const A = a || [], B = b || [];
        if (A.length !== B.length) { return false; }
        const set = new Set(A);
        for (const n of B) { if (!set.has(n)) { return false; } }
        return true;
    }

    // The body POSTed to /api/instruments/<iid>/labvision/tests: cleaned.
    function postBody(tests) {
        const c = clean(tests);
        return { tests: c.error ? [] : c.tests };
    }

    // True when the answer gave LabVision's test list (live or cached).
    function listRead(answer) {
        return !!answer && Array.isArray(answer.tests)
            && (answer.source === 'live' || answer.source === 'cached');
    }

    // The line that says where LabVision's list came from and what to do.
    // answer: {tests, source, error, sign_in} from GET /api/labvision/tests,
    // or null while asking; netErr is the network failure text when the hub
    // itself couldn't be reached.
    function noteText(answer, netErr) {
        if (!answer) {
            if (netErr) { return netErr + ' Only the saved tests are below.'; }
            return 'Asking LabVision for its tests…';
        }
        if (answer.error) {
            if (answer.source === 'cached') {
                return answer.error + ' This is its list from earlier.';
            }
            if (answer.source === 'unavailable' && answer.sign_in
                && answer.sign_in.can_sign_in === true) {
                return 'Sign in to LabVision in the From LabVision panel to list all of '
                    + 'its tests. Until then only the saved ones are below.';
            }
            return answer.error + ' Only the saved tests are below.';
        }
        if (answer.source === 'live' || answer.source === 'cached') {
            if (Array.isArray(answer.tests) && answer.tests.length > 0) { return ''; }
            return 'LabVision listed no tests. The saved ones are below.';
        }
        return 'LabVision did not give its test list. Only the saved tests are below.';
    }

    // "Ryan C (10.0.0.5)" -> "Ryan C"; a bare address stays as it is.
    function byName(by) {
        if (typeof by !== 'string' || by === '') { return ''; }
        const i = by.indexOf(' (');
        return i === -1 ? by : by.slice(0, i);
    }

    // Who chose them, under the popup's title.
    function savedText(choice, iid) {
        const gc = iid ? ' for ' + iid : '';
        if (!choice || choice.saved !== true) {
            return (iid || 'This GC') + ' asks for D2887 until someone chooses its tests.';
        }
        const by = byName(choice.by);
        if (by) { return 'Chosen' + gc + ' by ' + by + '.'; }
        return 'Chosen' + gc + '.';
    }

    // The drawer's words for an empty sample list, naming the chosen tests.
    function emptyListText(tests) {
        const names = tests || DEFAULT;
        if (names.length === 1) { return 'No samples with a ' + names[0] + ' test were logged that day.'; }
        if (names.length === 2) {
            return 'No samples with a ' + names[0] + ' or ' + names[1] + ' test were logged that day.';
        }
        if (names.length === 3) {
            return 'No samples with an ' + names[0] + ', ' + names[1] + ' or ' + names[2] + ' test were logged that day.';
        }
        return 'No samples with any of the ' + names.length + ' chosen tests were logged that day.';
    }

    // The line under the date row naming the saved choice.
    function savedLine(iid, tests) {
        return 'Saved for ' + (iid || 'this GC') + ': ' + (tests || []).join(', ') + '.';
    }

    // A sample's chosen tests, shown when more than one test is chosen.
    function sampleTests(sampleTestsOfSample, chosen) {
        if (!Array.isArray(sampleTestsOfSample) || !Array.isArray(chosen) || chosen.length < 2) { return ''; }
        const lower = chosen.map(n => n.toLowerCase());
        const hit = sampleTestsOfSample.filter(n => typeof n === 'string' && lower.indexOf(n.toLowerCase()) !== -1);
        return hit.join(', ');
    }

    const api = {
        DEFAULT, MAX_TESTS, MAX_NAME,
        ERR_EMPTY, ERR_TOO_MANY, ERR_NAME, ERR_NOT_A_LIST,
        validName, sortNames, clean,
        buttonText, buttonLabel,
        pickerItems, missingText, filterItems, showFind, noMatchText,
        choiceState, sameChoice, postBody,
        listRead, noteText, byName, savedText,
        emptyListText, savedLine, sampleTests,
    };
    root.LVTests = api;
    if (typeof module !== 'undefined' && module.exports) { module.exports = api; }
}(typeof window !== 'undefined' ? window : globalThis));