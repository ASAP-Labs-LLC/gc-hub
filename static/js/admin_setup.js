/* admin_setup.js: /admin/setup's form (templates/admin_setup.html), first use
   only: the one-time setup code and the new admin password. Every answer is
   read with GCSession.readJson, so a web page where data was expected (a hub
   error page, Cloudflare's) shows its HTTP status, never a parser error
   (tests/test_admin_setup_page_non_json.py runs this file in node). */
(function () {
    var form = document.getElementById("setup");
    var msg = document.getElementById("msg");
    function say(text, ok) { msg.textContent = text; msg.className = ok ? "ok" : "err"; }
    form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        var pw = document.getElementById("pw").value;
        if (pw !== document.getElementById("pw2").value) { say("The two passwords differ.", false); return; }
        var btn = document.getElementById("go");
        btn.disabled = true;
        fetch("/api/admin/setup", {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({password: pw, setup_code: document.getElementById("code").value.trim()})
        }).then(function (r) {
            return window.GCSession.readJson(r);
        }).then(function (res) {
            if (res.status === 201) {
                say("Admin password set. You can close this page.", true);
                form.querySelectorAll("input").forEach(function (i) { i.value = ""; i.disabled = true; });
            } else {
                say((res.body && res.body.error) || ("HTTP " + res.status), false);
                btn.disabled = false;
            }
        }).catch(function (e) { say(String(e), false); btn.disabled = false; });
    });
})();
