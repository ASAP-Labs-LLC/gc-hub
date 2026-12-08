# Deploying GC Hub on ASAPSV1 (one-time setup)

GC Hub is deployed by the same updater as COA Reviewer
(`C:\ASAPApps\updater\updater.py`, from `coa-reviewer/deploy/updater/`). The
updater is unchanged; gc is one more entry in its `config.json`. Everyday
releases are in [`RELEASING.md`](RELEASING.md). This file covers the steps
that have to be done by hand on the server, once.

Resulting layout (v2, the hub):

```
C:\ASAPApps\gc\
  releases\v2.0.0\      unpacked release (immutable), with its own .venv
  current               junction -> the live release
  data\                 GC_DATA_DIR: all state, never touched by a deploy
    gc.db                the hub store (samples, revisions, jobs, instruments, ...)
    backups\             gc-<date>.db + settings-<date>.json, nightly, 14 kept
    cdf\gc1\2026\09\    every received CDF, kept forever
    results\             gc1_results.csv (+ .gchub.json sidecar), unless an
                         instrument's export path points at the share CSV LEM tails
    settings.json
    exports\             report PDFs
    gc_comparison_standards\
    notifications.json
    admin-setup-code.txt until the admin password is set
    app.log              (rotating, 5 MB x 3)
    healthcheck\         the updater's scratch data dir for health checks
```

A v1.x install also left `distill_results.csv`, `processed_cdf\` and
`dircache.json` here. v2 neither reads nor deletes them.

## Before you start

- **Port 5560 must be free on ASAPSV1** (and 15560, the scratch port for health
  checks). Check with `netstat -ano | findstr :5560`. The app refuses to start
  while its port has a listener, so a leftover share copy on 5560 blocks it.
- **Confirm the Python that runs the updater.** It builds every release venv
  with its own interpreter (`sys.executable`), recorded as CPython 3.14.4 on
  ASAPSV1 on 2026-08-21 (coa-reviewer/requirements.txt); the pins target that
  and every pin has a Python 3.14 Windows wheel. Check it is still so:
  `schtasks /query /tn "<updater task name>" /v /fo list`, take the exe from
  "Task To Run", and run it with
  `-c "import sys,struct;print(sys.version, sys.executable, struct.calcsize('P')*8)"`.
  It must be 64-bit CPython (no 32-bit scipy wheels), 3.12 or newer; see
  RELEASING.md §3, "Dependency pins".
- **Google Chrome must be installed** for the QBench PDF upload (Selenium) and
  for kaleido's static chart export.

## Step 1: give the updater's PAT access to gc-hub

`ASAP-Labs-LLC/gc-hub` is **private**, unlike COA. Edit the fine-grained PAT
the updater uses (stored in Windows Credential Manager under
`asaplabs-github`) and add `gc-hub` to its repository access with read access
to Contents. Without it the updater cannot see gc-hub's releases at all.

## Step 2: add the `gc` entry to the updater config

Add this object to the apps list in `C:\ASAPApps\updater\config.json`:

```json
{"name": "gc", "repo": "ASAP-Labs-LLC/gc-hub", "root": "C:\\ASAPApps\\gc", "port": 5560, "scratch_port": 15560, "entry": "app.py", "data_env": "GC_DATA_DIR", "port_arg": "", "health_args": ["--no-tray"], "auto_switch": false}
```

What each field does for gc:

| Field | Effect |
|---|---|
| `data_env: "GC_DATA_DIR"` | The updater sets `GC_DATA_DIR=C:\ASAPApps\gc\data`: all state under that folder (`paths.py`), logging to `data\app.log`, and restarts that exit and let the updater relaunch. v2 **refuses to start** without it (exit code 2, the message names this file) |
| `port_arg: ""` | No `--port` flag; the port arrives as `PORT`, which always wins (`instance.resolve_port`) |
| `health_args: ["--no-tray"]` | Accepted and ignored by `app.py`. Any other unknown flag makes the app exit with an error, so a typo here fails the health check loudly |
| `auto_switch: false` | A healthy staged release waits until someone presses Settings > Restart ("Restart & install vX.Y.Z"). Leave it false until `/healthz` counts a running QBench upload or reprocess as activity (spec, Open items) |

Then restart the updater's scheduled task so it reads the new config
(`schtasks /end /tn "<updater task name>"`, then
`schtasks /run /tn "<updater task name>"`). The first poll (within ~5 minutes)
stages and health-checks the latest release.

## Step 3: first install (switch to v1.0.0 by hand)

On a fresh box there is no `current` junction and nothing is running, so there
is no Settings > Restart button to press, and the updater's supervision loop
cannot start the app on its own. **Until the first switch, `updater.log`
fills with failed starts; this is expected.** Every ~20 s it logs
`[gc] not serving on port 5560 — starting it` and then `[gc] failed to start`,
and after 3 starts in 15 minutes it logs CRITICAL
`[gc] has failed to stay up after 3 starts in 15 minutes — not restarting
again` on every pass until those starts are 15 minutes old.

1. Wait until the release is staged and healthy:

   ```
   python C:\ASAPApps\updater\updater.py status --config C:\ASAPApps\updater\config.json
   ```

   It is ready when it prints

   ```
   gc: DOWN (port 5560)  current=dev junction->None staged=v1.0.0 healthy=True
   ```

   (plus a `notes:` line from the health check). `healthy=False` means the
   staging failed: the `notes:` line and `C:\ASAPApps\updater\updater.log` say
   why. `staged=None` means it has not been polled yet, or the PAT cannot
   see gc-hub (Step 1).

2. Do the first install:

   ```
   python C:\ASAPApps\updater\updater.py switch --app gc --tag v1.0.0 --config C:\ASAPApps\updater\config.json
   ```

   This creates the `current` junction, starts the app and waits up to 60 s
   for `/healthz` to report `v1.0.0`. It exits 0 on success. There is no
   previous release to roll back to, so a failure here leaves the app down;
   `updater.log` gives the reason.

3. Hand the app to the updater service. `switch` started the app itself, as
   **the account that ran the command** (so with that account's `%APPDATA%`,
   where the QBench store lives, and it stops when that account logs off).
   - Restart the updater's scheduled task (`schtasks /end` and `/run` as
     above). This also clears the failed-start history, which the service
     keeps only in memory, so it is no longer "giving up".
   - Stop the copy `switch` started: `netstat -ano | findstr :5560`, then
     `taskkill /F /T /PID <pid>` for the LISTENING line. Within ~20 s the
     service starts it again as the task's account.
   - `updater.py status` should now show
     `gc: SERVING on 5560  current=v1.0.0 junction->v1.0.0 staged=v1.0.0 healthy=True`.

From here on, a new release is installed with Settings > Restart (see
`RELEASING.md` §4).

## Step 4: move existing settings into `C:\ASAPApps\gc\data\settings.json`

(v1.0.0 setup. For v2 the keys that matter are the calibration and the
corrections file, which seed `gc1` once at its first start, plus the analysis
and best-fit settings; see "Upgrading to v2" below.)

A fresh deploy starts **unconfigured**: no calibration, default analysis
settings. You can configure it from Settings in the browser, or carry over an
existing install's settings:

1. Stop the app. Pausing it first keeps the updater from starting it again
   while you edit:

   ```
   python C:\ASAPApps\updater\updater.py pause --app gc --config C:\ASAPApps\updater\config.json
   ```

   Pause does not stop a running app ("Stop it yourself if it is still
   running"), so then `netstat -ano | findstr :5560` and
   `taskkill /F /T /PID <pid>` for the LISTENING line. (Settings > Restart
   is not a stop: while paused, the app starts its own replacement.)
2. Copy the settings file of the copy you are replacing. On the machine and
   account that ran it, that is `%USERPROFILE%\.gc_viewer_settings.json` for
   port 5560, or `%USERPROFILE%\.gc_viewer_settings-<port>.json` for another
   port. Save it as `C:\ASAPApps\gc\data\settings.json`.
3. Edit the paths in it. Every one must be reachable **from ASAPSV1, by the
   account the updater's task runs as**:

   | Key | Set it to |
   |---|---|
   | `distill_output` | `C:\\ASAPApps\\gc\\data\\distill_results.csv`, or delete the key to take that default |
   | `processed_cdf_dir` | `C:\\ASAPApps\\gc\\data\\processed_cdf`, or delete the key |
   | `export_folder` | `C:\\ASAPApps\\gc\\data\\exports`, or delete the key |
   | `blank_cache_file` | delete it; it is re-derived from `processed_cdf_dir` on every load |
   | `comparison_defaults_dir` | `C:\\ASAPApps\\gc\\data\\gc_comparison_standards` (delete the key for that default), then copy the standard CDFs from the old folder into it |
   | `watch_dir` | the GC workstation's CDF folder as a **UNC path** (`\\\\host\\share\\...`) |
   | `calibration_cdf` | the calibration CDF as a UNC path, or a copy under `data\` |
   | `correction_factors_json`, `comparison_export_template`, `analysis_report_logo` | UNC paths if set |

   Keep `calibration_assignments`, `calibration_labels`, the `analysis_*`,
   `bestfit_*` and `sample_flag_rules` values as they are. They are the
   operator's work, and the calibration assignments are what the carbon
   labels come from (`distill.calibration_ladder`).
4. Resume, and the updater starts the app within ~20 s:

   ```
   python C:\ASAPApps\updater\updater.py resume --app gc --config C:\ASAPApps\updater\config.json
   ```

   Check Settings shows the paths you set. Use the same pause / stop / edit /
   resume sequence for any later hand edit of `settings.json`; the app
   rewrites the file whenever settings are saved from the browser.

Things to know about paths when the updater runs as **SYSTEM**:

- Mapped drive letters do not exist for SYSTEM. Use UNC paths.
- SYSTEM reaches network shares as the computer account (`ASAPSV1$`), so the
  share must grant that account access. The Selenium login file
  `\\ASAPServer\Labsharedrive\ASAP Lab Results\qbenchlogin.txt` is read the same
  way.
- Do not point an ASAPSV1 instance and a share copy at the same `watch_dir` or
  `distill_output`. Each would process every new file, and their writes to one
  results CSV are not coordinated across processes. Until phase 2 retires the
  share copies, retire a share copy before its folder moves to ASAPSV1.

## Step 5: enter the QBench API credentials (after rotating them)

**Rotate the QBench API client secret first.** The old values are in the
`gc-data` repository's history on GitHub and hardcoded in the `qbench_client.py`
still running from the share, so treat them as leaked. Create a new client
pair in QBench, and retire the old one once nothing uses it (the share copies
keep using the hardcoded pair until they are replaced or patched).

Then, in the deployed app: **Settings > QBench API**, enter Client ID, Client
Secret and the admin password, and press **Test & Save**. The app requests a
token with the pair and saves it only if QBench accepts it. The secret is never
shown again; the status line reads "Configured (…abcd)".

Where the store lands: `%APPDATA%\ASAPLabs\qbench.json` of **the account the
updater's scheduled task runs as**, which is the account the app runs as. For
SYSTEM that is:

```
C:\Windows\System32\config\systemprofile\AppData\Roaming\ASAPLabs\qbench.json
```

Settings > QBench API shows the exact path the running app uses. The file
holds the default pair plus any `profiles`; saving from Settings replaces only
the default pair and keeps the profiles. `QBENCH_STORE_PATH`,
`QBENCH_CLIENT_ID` and `QBENCH_CLIENT_SECRET` in the app's environment
override the store, but the updater does not set them, so the store is what
counts.

The app starts without credentials (the health check runs with none). Only
QBench lookups and uploads fail until they are entered.

## Admin password (v2, 2B1)

There is no default admin password. Until one is set, every admin action
(Set as Default, QBench API credentials, agent installers, and so on) is
refused with a message pointing to `/admin/setup`.

1. On ASAPSV1, open `C:\ASAPApps\gc\data\admin-setup-code.txt`. The same
   one-time code is in `C:\ASAPApps\gc\data\app.log`, in a WARNING line that
   starts "No admin password is set. Admin setup code: ...".
2. In a browser, open `http://asapsv1:5560/admin/setup` (the hub's own name
   or IP address; setup is refused under any other host name). Enter the code
   and the new password (at least 8 characters). The code file is deleted
   once the password is set. **From v3.0** this page is open without signing
   in only on the lab network and only until a password is set; through
   `https://gc.asaplabs.net` it needs a LabLink sign-in first (and still the
   code). Once a password is set, setup is closed everywhere.

**Forgotten password (reset).** Stop nothing; on ASAPSV1 run, from the
current release folder with its venv's Python:

```
python -c "import store; store.settings_kv.delete('admin_password', db=r'C:\ASAPApps\gc\data\gc.db')"
```

Then open `/admin/setup` (or restart the app): a **new** setup code is
written to `admin-setup-code.txt` and logged in `app.log`. Follow the steps
above. Agent tokens are not affected by a reset.

Wrong passwords are throttled per address (after 5 in a row, a growing
wait) and hub-wide (30 in 10 minutes); a restart clears the counters. The
hub-wide limit never applies on the server itself: if someone on the LAN has
exhausted it, RDP to ASAPSV1 and use `http://localhost:5560`.

**Protect the data folder.** On Windows the setup code file's 0600 mode is
ignored; the folder's ACL is what protects it. `C:\ASAPApps\gc\data` must be
on a **local disk** of ASAPSV1 (never a network share), readable only by
Administrators and the account the updater runs the app as. It holds the
setup code, `app.log` (which also contains the code while no password is
set), the store with the admin hash and agent-token hashes, and every CDF.
Check with `icacls C:\ASAPApps\gc\data` and remove `Users` / `Everyone`
entries if present.

**The share copies are v1.x.** They have no hub store and keep their own
behaviour until cutover; the hub's admin password does not apply to them.

**Agent installers and the hub URL.** From v3.0 an installer always points
at the **hub address**: the one set on Hub admin > *Hub address* (or the
Instruments page's *Hub URL for installers*, the same setting;
`POST /api/admin/hub-url {password, hub_url}`), else `https://gc.asaplabs.net`.
It also carries this machine's lab-network address (`http://<ASAPSV1>:5560`)
as `lan_url`, which the agent uses only when gc.asaplabs.net can't be reached
at all. An `http://` hub address is accepted only for a lab-network name or IP.
(v2.0–v3.0 refused a download from `localhost` until the URL was set.)

## Upgrading to v2 (the hub)

v2.0.0 is the hub: it no longer watches a folder. CDFs arrive from the GC-PC
agents (installed per PC at cutover, below), from the v1 history import, or
from **Load CDFs from a folder** on the Hub admin page, and each final result
is appended to the instrument's results CSV. Read the v2.0.0 release notes
(the GitHub release page for the tag) before installing; several numbers can
differ from v1's for documented reasons.

Before pressing Settings > Restart ("Restart & install v2.0.0"):

1. **Check v1 is not watching a live folder on ASAPSV1**: `updater.py status`,
   and `watch_dir` in `C:\ASAPApps\gc\data\settings.json`. v2 ignores it,
   so anything that folder still receives would stop being processed on the
   server.
2. **Make sure `settings.json` has what gc1 is created from**: the
   calibration (`calibration_cdf`, `calibration_assignments`,
   `calibration_sensitivity`) and `correction_factors_json` (the phase-1
   corrections file, reachable by the account the updater runs the app as).

On the first v2 start (all automatic, visible in `app.log` and the
notifications):

- `gc.db` is created and the instrument **gc1** is made from `settings.json`,
  with `live_since` = that moment: only injections from then on export
  automatically; anything older loaded later is **backfill** and needs an
  admin release.
- **gc1's correction factors are seeded once** from `correction_factors_json`
  into the hub (an info notification says so; check the values). If the file
  is missing or invalid (e.g. the share is unreachable at that moment), an
  error notification says so and gc1's samples wait as `pending_corrections`
  (never corrected with zeros); the hub retries the seed every 10 minutes, or
  enter the values on the Instruments page. From then on the factors are the
  hub's; **never enter GC factors in LEM** (they would be applied twice).
  Editing `correction_factors.json` later changes nothing in the hub.
- Settings in the browser can change only the flag rules and series colours
  freely, and the best-fit settings with the admin password. Paths (standards
  and export folders are fixed under `data\`), the corrections path and
  `blank_max_intensity_pa` are changed by editing `settings.json` on the
  server (pause / stop / edit / resume, Step 4). The calibration is each
  instrument's own, set on the Instruments and Calibration pages (admin
  password); `settings.json`'s calibration keys only create gc1's once.
  Saving the calibration page and adding, renaming or deleting comparison
  standards need the admin password; standards are added from a sample
  ("Set as comparison standard"), never from a server path.
- An **admin setup code** is written (see "Admin password" below). Set the
  password first: every admin action needs it.
- The nightly backup (from 1 AM, `data\backups\`, 14 kept, plus a copy of
  `settings.json`) and the job-table prune run inside the hub. A failed backup
  raises an error notification and is retried hourly.

Then continue with "Before cutover" below. What the admin pages do:

- **Hub admin** (`http://asapsv1:5560/admin/hub`, admin password):
  - **Import v1 history**: one instrument's v1 processed CDFs and results
    CSV, read-only on both. *Dry run* only classifies and writes nothing;
    *Start real import* runs it as a job (one admin job at a time),
    resumable, stoppable between batches (*Stop*); *Load last run* shows the
    previous run and fills the form. Every imported sample is backfill with
    v1's numbers stored verbatim (never recomputed, never exported
    automatically). This is how production gets its history.
  - **Load CDFs from a folder**: one-shot and read-only on the folder,
    resumable, in injection-time order; the hub **computes** what it loads.
    It is not the way to bring in history (the import is), and the parity
    check runs it on a scratch folder, never here (below). **Before a GC is
    cut over, never load CDFs of that GC injected after its `live_since`**
    without *force backfill*: they would be appended to the export while v1
    on the share still writes the same results to LEM's CSV, so LEM would
    get them twice.
  - **Exports**: each instrument's CSV, pending rows and refusals, with
    *Adopt*, *New path* and *Write fresh*. gc1 appends to
    `data\results\gc1_results.csv` until it is pointed at the share CSV LEM
    tails at cutover (below). *Write fresh* starts a new file with every
    exportable result; never point LEM at one without setting its tail
    offset to the end.
- **Instruments** (`http://asapsv1:5560/instruments`): add an instrument;
  per instrument its name, `live_since` and enabled flag, the results export
  path and *Adopt*, the calibration (a CDF from its own samples or an
  absolute path, then *Assign peaks…*), the 11 D86 correction factors (with
  a required reason and their history; GC-1's seed), methods seen and their
  mapping, the **backfill list** (*Release selected…* exports backfill
  samples), **conflicts** (*Keep existing* / *Replace*), the comparison
  standards per instrument, and the agent panel (status, clock skew, queue,
  last error, commands, *Download installer*, *Revoke token*).

## Upgrading to v3 (deviation bullets and comments)

v3.0.0 changes how analysis reports read (one bullet per deviating range,
sharp-peak rules, comments); no D2887/D86 number or results CSV changes. Read
the v3.0.0 release notes first. Nothing needs editing on the server:

- On the first v3 start the database is migrated to schema v2 (three new
  tables, nothing existing changed) after a copy to
  `data\backups\pre-migrate-1-<time>.db`; `app.log` says so.
- The four comment presets are seeded once; review or reword them on
  **Hub admin > Comment presets** (admin password) before operators use
  them, since QBench PDFs may reach customers.
- The Instruments page's **LEM machine** dropdown reads LEM's public list from
  `https://lem.asaplabs.net` (read-only). To point it elsewhere, set `lem_url`
  (a bare `http(s)://host[:port]`, not this machine or a link-local address)
  with the admin password: `POST /api/settings` with JSON
  `{"lem_url": "https://…", "password": "…"}`; or set the `LEM_URL`
  environment variable for the hub, which wins over the setting.
- Since v9.3 alerts go to each computer or phone as its browser's own
  notification (Web Push; [Alerts](#alerts-web-push-since-v93)), straight
  from the hub to Google's, Apple's, Microsoft's or Mozilla's push service
  over https. ntfy and the `NTFY_URL` variable are gone (a leftover
  `NTFY_URL` is ignored). `LABVISION_URL` still wins over the
  `labvision_url` setting, as `LEM_URL` does over `lem_url`.
- The deviation-bullet thresholds were tuned on synthetic data. Before
  relying on them, run the Analysis tab on a few real runs whose answer is
  known and adjust Settings > **Deviation Bullets** (admin password) if
  needed.
- **Rollback** (`updater.py rollback --app gc`) to v2.0.0 is safe: it starts
  on the migrated database, but its reports omit comments and use v2's
  bullets, and it writes no `report_log` rows. Comments made under v3 are
  kept and reappear after upgrading again.

## Sign-in and gc.asaplabs.net (v3.0)

From v3.0.0 every page and API needs a signed-in session (LabLink, as in COA
Reviewer), on the lab network and through `https://gc.asaplabs.net` alike.
Exceptions: `/healthz` (the updater), the sign-in routes, the agents'
bearer-token paths (`/api/ingest`, `/api/agent/heartbeat|results|package|
package.zip`), and the hub tray's own calls from ASAPSV1 itself. Read the
v3.0.0 release notes; then, **before** installing it:

**1. The tunnel.** `gc.asaplabs.net` is a Cloudflare tunnel (cloudflared,
same account as `coa.asaplabs.net`). Its ingress for `gc.asaplabs.net` must
point at `http://localhost:5560` (the hub). The hub trusts Cloudflare's
`CF-Connecting-IP` and `X-Forwarded-Proto` only from **loopback**, so with
cloudflared on ASAPSV1 there is nothing to set. If cloudflared runs on another
machine, add its address to `C:\ASAPApps\gc\data\settings.json` and restart
the hub:

```json
"trusted_proxies": ["10.0.0.7"]
```

(a list of IPs or CIDRs; a comma-separated string also works). Without it,
every tunnel user shares that machine's address, and the tunnel counts as
the lab network (no https redirect, the admin break-glass offered).

**2. Cloudflare settings for gc.asaplabs.net** (dashboard, the
`asaplabs.net` zone):

- **SSL/TLS > Edge Certificates > Always Use HTTPS: on.** The hub also
  redirects plain `http://` through the tunnel to `https://` (308) and sends
  HSTS, but `http://gc.asaplabs.net` must never be served. (The hub learns the
  scheme from cloudflared's `X-Forwarded-Proto` or `CF-Visitor`; if neither
  arrives, sign-in through the tunnel is refused with "Sign in over https".)
- **The agents' WAF skip rule.** Agents call `/api/ingest` and `/api/agent/…`
  with their bearer token, not a browser; a Cloudflare challenge would stop
  them (the agent tray then says "Cloudflare blocked the agent: add the WAF
  skip rule in DEPLOY.md"). Security > WAF > Custom rules > Create rule:
  *Skip GC agents*; expression
  `(http.host eq "gc.asaplabs.net" and (starts_with(http.request.uri.path, "/api/ingest") or starts_with(http.request.uri.path, "/api/agent/")))`;
  action **Skip**, and tick: all remaining custom rules, **Browser Integrity
  Check**, **Security Level**, and (Security > Bots) **Super Bot Fight Mode**
  for these requests. Place it first. Those paths stay bearer-token protected
  by the hub. (Cloudflare refuses urllib's default User-Agent with `403 error
  code: 1010`; the agent and the hub send their own, `gc-agent/<version>` and
  `gc-hub/<version>`.)
- Uploads are capped at 25 MB by the hub, under Cloudflare's 100 MB limit; an
  upload slower than Cloudflare's 100 s is answered 524 and retried by the
  agent (the hub drops the duplicate).

**3. LabLink sign-in.** The hub asks LabVision (`https://labvision.asaplabs.net`,
or `LABCORE_URL`) with `POST /api/login`, the endpoint COA uses; it keeps no
LabLink password. Failed sign-ins are throttled in the hub (per address and
user 5 in 10 minutes, per address 30, and 100 hub-wide through Cloudflare;
a restart clears them), and **LabCore's own lockout is shared with COA
Reviewer**: someone who mistypes here also counts there.

**4. The admin password is the break-glass.** When LabVision is down, "Sign in
with the admin password" works on the lab network and on ASAPSV1 itself,
never through gc.asaplabs.net. Admin actions still need the admin password on
top of any session. Changing it signs every break-glass session out.

**5. After the update.** Everyone signs in once. On Hub admin, *Signed-in
sessions* lists who is signed in (Revoke, Revoke all for this name);
Maintenance deletes sessions that ended more than 30 days ago. `app.log`
records every sign-in (name, method, address) and failed sign-in (address,
method, a hash of the username; never a password or card code).

**Rollback warning.** Schema v3 adds a sessions table and three name columns;
older releases start on it, **but a release before v3.0.0 has no login**:
rolling back makes everything at gc.asaplabs.net public again. **Before**
`updater.py rollback --app gc`, pause the `gc.asaplabs.net` public hostname
(Zero Trust > Networks > Tunnels > the tunnel > Public hostnames: delete or
disable it), and restore it only after upgrading to v3.0+ again.

**Diagnostics.** The bundle's database copy keeps the sessions (name, method,
address, times) with every token hash nulled; its download link needs a
signed-in session.

## Before cutover (once, for both GCs)

The spec's "Cutover runbook", steps 1 to 4, plus the parity check. Until a GC
PC is cut over, its v1 copy on the share keeps processing and writing LEM's
CSV; the hub holds that GC's history only as backfill.

1. **v2 is running and the GC PCs can reach it.** `updater.py status` shows
   `current=v2.x`. Open port 5560 inbound in the Windows firewall on
   ASAPSV1 (elevated Command Prompt):

   ```
   netsh advfirewall firewall add rule name="GC Hub 5560" dir=in action=allow protocol=TCP localport=5560 profile=domain,private
   ```

   Check from each GC PC: `curl http://asapsv1:5560/healthz` answers
   `{"status": "ok", ...}`.
2. **Set the admin password** with the setup code ("Admin password"
   above). Then on the Instruments page set *Hub URL for installers* to
   `http://asapsv1:5560`, and **create GC-2**: *Add an instrument*, id
   `gc2`, name `GC-2`. Leave its `live_since` empty: until it is set,
   everything GC-2 sends is backfill.
3. **Set each instrument's calibration and corrections.**
   - Calibration (Instruments page, the instrument's calibration panel):
     GC-1's came from `settings.json`; check it shows as usable. For GC-2,
     copy the calibration CDF its v1 copy uses (`calibration_cdf` in that
     PC's `%USERPROFILE%\.gc_viewer_settings.json`) to
     `C:\ASAPApps\gc\data\calibration\gc2\`, enter that absolute path, *Use
     path*, then *Assign peaks…* the way GC-2's v1 Calibration page has them.
   - Corrections: check GC-1's seeded values against its
     `correction_factors.json` (the info notification from the first start
     names the file). Enter GC-2's 11 values (from GC-2's v1
     `correction_factors_json`) with a reason, and *Save corrections*.
     GC-2's samples wait as `pending_corrections` until then.
   - **Confirm that LEM holds no GC correction factors.** The hub's rows are
     already corrected; factors in LEM would be applied twice.
4. **Copy each GC's legacy folders to ASAPSV1** (read-only on the source).
   Take the paths from that PC's v1 settings
   (`%USERPROFILE%\.gc_viewer_settings.json`: `processed_cdf_dir`,
   `distill_output`, `correction_factors_json`). Copy the CDFs **first**,
   then the CSV, so every copied CDF that v1 processed has its row. Keep
   these folders: the cutover re-copies into them, and the history import
   matches rows by CSV path. In a Command Prompt (cmd.exe) on ASAPSV1:

   ```
   robocopy "<GC-1 processed_cdf_dir>" C:\ASAPApps\gc\legacy\gc1\processed_cdf /E /COPY:DAT /DCOPY:T /R:2 /W:5
   robocopy "<folder of GC-1 distill_output>" C:\ASAPApps\gc\legacy\gc1 "<its file name>" /COPY:DAT /R:2 /W:5
   robocopy "<GC-2 processed_cdf_dir>" C:\ASAPApps\gc\legacy\gc2\processed_cdf /E /COPY:DAT /DCOPY:T /R:2 /W:5
   robocopy "<folder of GC-2 distill_output>" C:\ASAPApps\gc\legacy\gc2 "<its file name>" /COPY:DAT /R:2 /W:5
   ```

   `/COPY:DAT /DCOPY:T` keeps file and folder times (a CDF without an
   injection stamp is timed by its file time). Robocopy exit codes 0 to 7
   are success; 8 or more means some files failed: read its output and
   re-run. The account the app runs as must be able to read
   `C:\ASAPApps\gc\legacy`.
5. **Parity check, GC-1 then GC-2** (next section). The go-live gate:
   PASS, with no `unexplained` difference.
6. **First full history import, both GCs** (Hub admin > *Import v1
   history*). For each instrument: pick it; *Processed CDF folder*
   `C:\ASAPApps\gc\legacy\gc1\processed_cdf`; *Results CSV*
   `C:\ASAPApps\gc\legacy\gc1\<its file name>`; *Folder aliases* the
   processed folder(s) v1 wrote into the CSV's `Source File` column, as they
   appear there, comma-separated. Press **Dry run** first and review it
   (rows not imported, conflicts, rejected and truncated files, time
   corrections); then **Start real import** and wait for the job to finish.
   Repeat for GC-2 with its folders. Imported samples are backfill: nothing
   is exported, and LEM sees nothing. Conflicts it reports are resolved on
   the Instruments page (*Keep existing* / *Replace*).

### Parity check before cutover

`tools/parity_report.py` compares the hub's numbers with v1's, row by row
(31 columns, exact strings), and names the reason for every difference. It
runs on a **scratch data folder, never on production**: the loader computes
the history there, which in production would collide with the history import.
`--copy-instrument-from` gives the scratch store production's instrument (its
calibration CDF and assignments, method map and hub correction factors, read
from production's `gc.db` read-only), plus production's `settings.json` and
comparison standards. The live hub keeps running and plays no part.

Do this after "Before cutover" steps 3 and 4, in a Command Prompt (cmd.exe,
**not** PowerShell: its `>` writes UTF-16, which the report can't read) on
ASAPSV1:

```
cd /d C:\ASAPApps\gc\current
set PY=C:\ASAPApps\gc\current\.venv\Scripts\python.exe
set P=C:\ASAPApps\gc\parity

rem GC-1: load and compute the copy in a new scratch folder (the loader creates it)
%PY% tools\load_folder.py --data-dir %P%\gc1 --copy-instrument-from C:\ASAPApps\gc\data --process --json gc1 C:\ASAPApps\gc\legacy\gc1\processed_cdf > %P%-gc1-load.json
echo %ERRORLEVEL%

rem GC-1: the report, scoped to exactly what was loaded
%PY% tools\parity_report.py --data-dir %P%\gc1 --v1-corrections "<GC-1 correction_factors_json>" --sample-ids @%P%-gc1-load.json gc1 "C:\ASAPApps\gc\legacy\gc1\<its file name>"
echo %ERRORLEVEL%
```

GC-2 is the same with `gc2` and its folders (`--data-dir %P%\gc2`,
`%P%-gc2-load.json`, GC-2's v1 `correction_factors_json`, its CSV). The copy
creates GC-2 in the scratch store, so GC-2 must exist in production with its
calibration and corrections set (step 3).

**The loader** exits 0 (loaded), 1 (loaded, but some files were rejected:
see `rejected_files` in the JSON; truncated CDFs are refused on purpose) or 2
(nothing loaded: the message says why, e.g. the instrument doesn't exist in
production or its calibration CDF is missing). It refuses `--process` on a
folder a hub has served and refuses to copy an instrument into one: the
scratch folder must be new. If a crash leaves `%P%\gc1\.gc-load-folder.lock`
behind, delete it by hand once no loader is running.

**The report** prints a verdict line, a line per tag, and the CSV and HTML it
wrote (in `%P%\gc1\reports\`), and exits 0 for PASS, 1 for FAIL. Read:

- `PASS: every difference is explained` or `FAIL: <reasons>`, then *rows
  numerically verified* (must be more than 0) and *v1 rows outside the
  scope* (rows whose CDFs were not in the copy; information only).
- `[info]` tags are expected, documented differences (see the release
  notes): `source-file` (the hub records its relative CDF path),
  `injection-time-fix` (v1's misparsed stamp), `blank-rule`,
  `auto-detect-off` and `corrections` (each claimed only when recomputing
  the way v1 did reproduces v1's row exactly; the HTML shows the largest
  absolute difference for each), `d86-monotonic` (v7.0.0: v1's corrected
  D86 fell below an earlier cut there and the hub holds it at that earlier
  value; claimed only when the two rows show exactly that),
  `method-excluded` (an accepted non-D2887 method), `not-in-hub`,
  `v1-short-row`.
- `[FAIL]` tags, and what to do:
  - `method-not-accepted`: method names the hub doesn't process (listed
    under *methods not processed*) that haven't been accepted. Only if they
    are confirmed gasoline (D7096) runs, re-run the report with
    `--accept-excluded-method <name>` for each (e.g.
    `--accept-excluded-method D7096.M`; repeatable, any case). A D2887 name
    (`SIMDISB.M`, `SIMDISTB.M`, or one mapped to D2887) can never be
    accepted: fix the method mapping in production instead, then redo the
    check in a new scratch folder.
  - `not-processed`: a sample has no result. `--process` empties the queue,
    so the sample is held (e.g. `awaiting_calibration`): fix production's
    calibration and redo the check in a new scratch folder.
  - `review-method`: a CDF with no method name. No flag accepts it; look at
    the file and decide with Ryan.
  - `no-v1-row` / `lab-id-other-time`: a loaded CDF with no v1 row. If the
    CSV was copied before the CDFs, re-copy the CSV and re-run the report.
    If v1 really never wrote a row for it (an orphan CDF; the history import
    counts these as `orphans` too), there is nothing to compare: note the
    file for sign-off and re-run the report with `--sample-ids` listing the
    JSON's `sample_ids` without that sample's id (e.g. `--sample-ids
    1,2,3,4`).
  - `ambiguous-match`, `not-verified`: see those rows in the CSV/HTML.
  - `unexplained`: a real difference. **Stop: do not cut over.** Keep the
    report's CSV and HTML and send them to Ryan.
- The HTML also lists the instrument's open conflicts; resolve those in
  production before sign-off.

After sign-off, keep the reports (copy `%P%\gc1\reports` and
`%P%\gc2\reports` somewhere safe), then delete the scratch folders
(`rmdir /s /q C:\ASAPApps\gc\parity` and the `parity-*-load.json` files).
Keep `C:\ASAPApps\gc\legacy` until both GCs are cut over.

## Cutover runbook (per GC PC)

Cut over one PC at a time, **in this exact order**, so no row is lost or
written twice between steps (spec, "Cutover runbook"). The order is: stop v1
writing, adopt, then `live_since`.

1. **Stop v1 on that PC.** Quit `run.pyw` (tray > Quit) and remove its
   autostart (Startup folder shortcut or scheduled task). Check nothing still
   listens on its port (`netstat -ano | findstr :5560`, `taskkill /F /T /PID
   <pid>`). From now on nothing processes that GC's new runs until step 6,
   and nothing writes LEM's CSV.
2. **Re-copy and re-import the delta.** Run that GC's two robocopy commands
   from "Before cutover" step 4 again (CDFs first, then the CSV, into the
   same folders), then Hub admin > *Import v1 history* for that instrument
   with the same folders and CSV path (*Load last run* fills them): *Dry
   run*, then *Start real import*. It picks up only what v1 processed since
   the first import; otherwise it is a no-op. Review the summary.
3. **Point the export at the CSV LEM tails, and adopt it** (spec D9b: the
   hub, not the agent, feeds LEM). Instruments page > that instrument >
   *Results export*: enter the share CSV that v1 wrote and LEM tails (that
   PC's `distill_output`, as a UNC path), *Set path*, then *Adopt the file
   as it is*. The hub appends after its current content, so LEM's read
   position carries on. The account the app runs as (for SYSTEM, the
   computer account `ASAPSV1$` on the share) needs write access to the file
   **and** create/rename/delete rights in its folder, for the sidecar
   (`<file>.gchub.json`), its temp file and the lock file; *Adopt* refuses
   with that reason otherwise. Rows the hub appended to its own
   `data\results\<id>_results.csv` before the switch stay there; only
   pending rows follow the adopt. Adopt only after step 1: a file that
   changes behind the hub's back is refused until it is adopted again.
4. **Check the GC PC's clock.** On the PC:
   `w32tm /stripchart /computer:asapsv1 /samples:3 /dataonly`. `live_since`
   is compared with the GC's own clock; fix an offset of more than a minute
   or two before the next step.
5. **Set that instrument's `live_since` to now** (the GC's local time) on
   the Instruments page, and *Save settings*. Anything injected before it
   that arrives later is backfill: it is listed in the backfill list and
   never exported until released.
6. **Install the agent.** Instruments page > that instrument > *Download
   installer* (it mints a new token; downloading again revokes the
   previous one). Copy the unzipped folder to the PC and **double-click
   `install.pyw`**, so it runs with the Python that runs `run.pyw` (which
   has `pystray` and `Pillow`). It takes `watch_dir` from that PC's v1
   settings, registers autostart and starts the agent. It does **not** ask
   for a results mirror: the mirror is optional and off. Only if LEM tails a
   CSV local to that PC, which the hub can't write, run the installer from a
   Command Prompt with that Python and `--mirror-path "<csv>"` (it adopts
   the existing file). Delete `install.json` afterwards when asked (it holds
   the token). Files v1 already processed dedupe by sha256 against the
   imported copy.

Then watch the first sync on the Instruments page: the agent panel turns
healthy (clock skew under 2 minutes, queued files draining, no rejected
files), the first live sample is final, the *Results export* shows no
pending rows or refusal, and LEM picks up the hub's first appended row. Agent
commands (*restart*, *pause*, *resume*, *retry-rejected*) are taken at the
agent's next heartbeat. Only after the last GC is cut over is v1 retired.

## Updating the share copies (v1.x only, from `maint/v1`)

The GC PCs keep running v1.x from `\\ASAPServer\Labsharedrive` with `run.pyw`
until each is cut over to the agent. **v2 cannot run there** (no
`GC_DATA_DIR`, no `run.pyw`): never copy a v2 release onto the share.

Share fixes come from the branch **`maint/v1`**, cut at v1.1.0. They are
**never published as GitHub releases**: the updater installs whatever GitHub
calls "latest", so a v1.x release published after v2 would downgrade ASAPSV1.
If a fix needs a tag at all, create the release with `make_latest=false`
(`gh release create v1.1.1 --latest=false ...`) and check the latest release
is still v2 afterwards (`gh release view`). Build the tree to copy locally
from the branch (`git checkout maint/v1 && bash scripts/package_release.sh
v1.1.1 "$TMPDIR/v1pkg"`).

If Ryan approves copying a fix onto a share copy:

1. **Copy the whole tree, never individual files.** `app.py` imports
   `paths`, `restart_policy`, `restart_update`, `supervisor`, `version` and
   `qbench_secrets`, so an `app.py` copied on its own does not start. Use the
   contents of the `maint/v1` package (which also carries `VERSION`) and copy
   them over the share folder. The zip holds no state, so
   the folder's results CSV, `processed_cdf` and caches are not touched.
   Quit `run.pyw` (tray > Quit) first: it restarts the server whenever a
   `.py` file changes, which mid-copy means starting a half-copied tree.
2. **Stop any orphaned server still holding the port.** A restart from inside
   the app (Settings > Restart, or the 3 AM auto-restart) starts a new server
   process that `run.pyw` does not track, so quitting `run.pyw` can leave it
   running with the old code. Check with `netstat -ano | findstr :5560` (or
   that copy's port) and `taskkill /F /T /PID <pid>` for the LISTENING line.
   Then relaunch `run.pyw`.
3. **Enter the QBench API pair once per Windows account.** The old share
   `qbench_client.py` had the pair hardcoded. This tree reads
   `QBENCH_CLIENT_ID`/`QBENCH_CLIENT_SECRET` from the environment or
   `%APPDATA%\ASAPLabs\qbench.json`, so on each GC PC, as the Windows account
   that runs `run.pyw`, open **Settings > QBench API** and press **Test &
   Save** (Step 5). Until then QBench lookups and uploads fail.
4. **Scan, Reprocess, Export to LIMS and Rebuild DB return 409** ("Watch
   folder is not configured") while the instrument folder (`watch_dir`) is
   unreachable, for example when the share or the GC PC's folder is offline.
   They work again once the folder is reachable; nothing needs restarting.

## Hub tray on ASAPSV1

The hub runs in the background under the updater (a scheduled task, launched
with `DETACHED_PROCESS`, as SYSTEM or the updater's service account), so it
has no window and no icon: a tray icon inside it would sit in session 0,
where nobody sees it. The **hub tray** (`tray\hub_tray.pyw`, shipped in every
release) is a separate small program for the admin logged on to ASAPSV1. It
shows how the hub is doing and lets you pause it or stop it if it is slowing
the server down. It talks to the hub at `http://127.0.0.1:5560` only (from
v3.0 its pause/stop/restart calls need no sign-in because they come from
ASAPSV1 itself, and they are refused through gc.asaplabs.net). "Open in
browser" opens the hub address from the hub's status (`https://gc.asaplabs.net`
unless set otherwise on Hub admin), else `hub_url` in the tray's config, else
`http://localhost:5560`.

**Install (once, as the admin who uses ASAPSV1).** Log on to ASAPSV1 (RDP),
open a command prompt (not elevated) and run, via the `current` junction so
autostart follows every update:

```
C:\ASAPApps\gc\current\.venv\Scripts\pythonw.exe C:\ASAPApps\gc\current\tray\hub_tray.pyw --install
```

This registers the tray to start at **your** logon
(`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, value
`ASAPLabs GC Hub Tray`) and starts it now. Only one tray runs per logon
session (a `Local\` mutex: a second start in the same session exits; two
RDP sessions each get their own). `--uninstall` removes the autostart (a running tray
stays until *Exit tray*). The tray runs with the release's own `.venv`:
`requirements.txt` pins `pystray` (Windows only) and `psutil`, next to the
`Pillow` and `six` pins that were already there, so nothing else is
installed. When the updater switches to a new release, the tray notices the
new version and restarts itself from `current` (so the old release folder is
not held open when the updater prunes it). Its log is
`%LOCALAPPDATA%\ASAPLabs\gc-hub-tray.log`. Settings are optional: copy
`tray\tray.example.json` to `%APPDATA%\ASAPLabs\gc-hub-tray.json` and keep
only what you change (port, the updater's paths, the amber thresholds).
Without a `port` there, the tray uses the `gc` entry's port from the
updater's `config.json` when it can read it, else 5560.

**The icon.** Green: running. Amber: busy (the hub process has used more
than half a CPU core for a whole minute, or more than 25 jobs are due) or
processing is paused. Red: stopped or not answering. It polls
`GET /api/hub/status` every 5 s, and less often (up to once a minute) while
the hub does not answer. The status is cheap and never waits on the
database: its queue numbers come from a cache the hub refreshes every 5 s
(`stale: true` if that could not be read for 15 s), so a busy or locked
store can never slow the updater's `/healthz`, which carries the same numbers
under `hub`. Polling it is not activity, so it never blocks the 3 AM
restart (nor does a paused hub's waiting queue).

**The menu (right-click).**

| Item | What it does |
|---|---|
| Status line | Version · running/processing paused/stopped · CPU (share of one core) · RAM · jobs queued |
| Open in browser | `http://localhost:5560` |
| Pause processing / Resume processing | Stops (starts) the hub's background work: the Worker, the export to the results CSVs and the nightly maintenance (a job or an append in progress finishes first; the icon changes when it has). The web app keeps serving and the agents keep sending: new samples wait as *received* and are processed on Resume. It survives a restart (stored in `gc.db`) and a notification stays up in the app while paused. Admin password |
| Restart (Restart & install vX) | Same as Settings > Restart: a plain restart, or installs the staged release |
| Stop hub | Stops the hub completely (below). If it is in the middle of something (a QBench upload, a processing job, an export append, an admin job or a diagnostics build), the tray names it and asks whether to **stop anyway**. Admin password |
| Start hub | Runs the updater's `resume` (below) |
| Exit tray | Closes the icon only; the hub is not touched |

The admin password is asked for when an action needs it and kept **in
memory** until it has not been used for 15 minutes (never on disk; set
`remember_password` to false to be asked every time). Pause, Resume and Stop
are refused from any other machine: they answer only on loopback
(`127.0.0.1`/`::1`) with a loopback `Host` (so a web page cannot reach them
by DNS rebinding), with the admin password, as JSON. The pause notice and
the `paused` file name the Windows user who did it, e.g.
`paused by ryan (127.0.0.1)`.

**Why Stop pauses the updater.** The updater restarts any app that stops
serving within ~20 s (`supervise()`), so simply exiting would be undone. Stop
therefore writes the updater's own hold, `C:\ASAPApps\gc\data\paused` (the
file `updater.py pause --app gc` writes; the text says who stopped it and
when), then stops the hub's threads and exits. A paused updater normally
makes the hub start its own replacement when it restarts; an explicit Stop
never does. While the file exists, the updater leaves gc alone (it still
stages new releases, but does not switch or start them).

Not handled, because they are narrow and a person is at the keyboard: a Stop
in the seconds while the updater itself is switching releases or answering a
*Restart & install* (the updater's `switching` hold and the new release's
start can race the exit; if the hub comes back, stop it again), and a Stop
while Settings > Restart is already restarting the hub (the restart never
respawns after a Stop, but the updater may already have been asked to
switch).

**How Start works.** *Start hub* runs
`updater.py resume --app gc --config C:\ASAPApps\updater\config.json` (with
the release's Python; the updater needs nothing else), which deletes
`paused`; the updater's next supervision pass (within ~20 s) starts the hub,
and the icon turns green once it answers. The data folder and the updater
are Administrators-only, so from an unelevated tray this usually needs
elevation: the tray tries the command, then removing the file itself, and
then offers to run the command as an administrator (a UAC prompt). By hand,
from an elevated prompt:

```
"C:\Program Files\Python314\python.exe" C:\ASAPApps\updater\updater.py resume --app gc --config C:\ASAPApps\updater\config.json
```

(use the updater's own Python, see *Before you start*). The same caveat means
an unelevated tray may show a stopped hub as "not responding" rather than
"stopped (updater paused)": it cannot see the `paused` file; the menu offers
Start hub either way, and then only says the hub *should* start within
~20 s if the updater is running (if it stays red, check the updater's
scheduled task and `updater.log`).

## Restore after a purge

**Hub admin > Purge instrument data** (v4.0) removes one instrument's samples
(all, or only its backfill samples) and everything that belongs to them. It
never deletes a file: before it touches anything it copies the whole database
to `data\backups\pre-purge-<instrument>-<UTC time>.db` (the nightly pruning
only removes `gc-<date>.db`, so this copy stays until you delete it), and it
moves the purged samples' CDFs to `data\purged\<instrument>-<UTC time>\`,
keeping their layout under the data folder (`cdf\gc1\2026\09\…`), with a
`manifest.json` listing every file moved and kept. The purge's notification
names both.

**While it runs** that instrument's processing pauses and its agent's uploads
are answered "purge in progress; retry" (the agent resends them afterwards);
the other instruments carry on. Operator actions on the purged instrument's
samples (reprocess, Export to LIMS, reports, QBench uploads) are not paused:
they may act on samples that are about to be removed, so leave that instrument
alone until the purge has finished. The hub cannot be restarted or stopped
during a purge, not even with "anyway" (below, *Restart and background work*).

**If the hub stops in the middle** (a power cut, a crash), nothing is left
half done: the purge keeps a journal (`manifest.json` in its purged folder).
At the next start, a purge that had not yet changed the database is abandoned
(its unused backup deleted); one that had is finished (the remaining files
moved, the results file's record updated). A notification says which.

**To undo a purge**, restore the backup. **This rolls back every instrument,
not only the purged one, to the moment of the backup**: runs any GC received
after it (GC-2's too) disappear from the hub, although their CDFs stay on disk
under `data\cdf\`, and the agents do not send them again. Do it soon after the
purge, or not at all. Afterwards, load any runs received since the backup
again with **Hub admin > Load CDFs from a folder** (from the GC PC's data
folder, copied to the server).

1. **Check the purge has finished**: `manifest.json` in
   `data\purged\<instrument>-<time>\` must say `"state": "done"` (or
   `"abandoned"`: then nothing was removed and there is nothing to restore).
   If it says `pending` or `committed`, the hub stopped in the middle: start
   it once and let it finish (a notification says "finished after a
   restart"), then continue. Restoring over a half-finished purge would leave
   its files split between `cdf\` and the purged folder.
2. **Stop the hub**: hub tray > *Stop hub* (or `updater.py pause --app gc
   --config C:\ASAPApps\updater\config.json`, then stop the process). Check
   `http://localhost:5560/healthz` no longer answers.
3. **Keep the current database** aside: move `data\gc.db`, and
   `data\gc.db-wal` and `data\gc.db-shm` if they are there, into a new folder
   `data\backups\after-purge-<time>\`. None of the three may stay next to the
   restored file: SQLite would apply a leftover `-wal` to it.
4. **Copy the backup over the database**: copy
   `data\backups\pre-purge-<instrument>-<time>.db` to `data\gc.db`.
5. **Move the files back**: move the `cdf` folder inside
   `data\purged\<instrument>-<time>\` into `data\`, merging with the existing
   `data\cdf` (no file there has the same name: the purge only moved files
   whose rows it deleted). Leave `manifest.json` behind.
6. **Start the hub**: tray > *Start hub* (or `updater.py resume --app gc
   --config C:\ASAPApps\updater\config.json`).
7. **Check every instrument's results file** on **Hub admin > Exports**, not
   only the purged one's: any instrument that appended rows after the backup
   (GC-2 included) now shows *refused: ledger-mismatch*, because the restored
   database does not know those rows. For each one, open its CSV, check that
   its last rows are not duplicated, then **Adopt** it. If *New results file*
   was used during the purge, the purged instrument points at its old file
   again (the backup's setting); change it with *New path* if needed.

The results CSVs themselves were never edited by the purge: rows appended
before it are still in the file, and runs sent again after it are appended
again.

## Restart and background work

A restart (Settings > *Restart* or *Restart & install*, the tray's *Restart*)
and the tray's *Stop* first check for background work: a folder load, a
history import or its dry run, a purge, a diagnostics bundle being built or
waiting to be downloaded, a report ZIP, a QBench upload, and processing jobs
running. If there is any, the hub answers "busy" and names it; *Restart
anyway* / *Stop anyway* interrupts it. **A purge can never be interrupted**:
restart and stop are refused until it has finished. While any of that work
runs, `/healthz` reports `idle_seconds: 0`, so the updater never installs an
update in the middle of an import.

These checks are the hub's own: **the updater's command line does not ask**.
`updater.py pause`, `stop` or a `switch` run by hand (and Windows shutting
down, or a power cut) end the process whatever it is doing. Nothing is lost
that way either: a purge is finished or abandoned from its journal at the next
start, and an interrupted history import is marked and resumes (below). Admin
jobs cannot start until the hub has done that at start-up ("the hub is still
starting; try again shortly"), nor while a restart is under way.

A history import interrupted anyway (a forced restart, a power cut) loses
nothing: each batch is saved as a whole, and the next start marks the run
*interrupted* and raises a notification ("History import for GC-2 was
interrupted by a restart after N of M; press Start to resume, nothing was
lost"). Press *Start real import* again with the same folder and CSV: it
resumes, and the result is the same as an uninterrupted import. A folder load
is resumable the same way (already-loaded files are duplicates).

## Roll back from the browser (v9.0.0)

From v9.0.0, Admin · Server has **Roll back to vX.Y.Z**, so a bad release can
be undone without remote desktop. It asks for the admin password and the
version typed to confirm. The updater on ASAPSV1 does the work: it holds the
release you leave (it never installs itself again), switches to the release
that ran before it, checks `/healthz`, and switches back by itself if that
one won't start. Busy work is handled like Restart (a purge refuses it; anything else
asks "Roll back anyway"). A GC running a sequence is not a reason to refuse:
the confirmation names it, and it stops after the run in progress.

**Before rolling back to v8.4.0, check the Vetting page.** v8.4.0 has no
vetting gate: after a rollback every new result goes out unchecked, and the
held ones go out on a reprocess, a Write fresh or a QBench upload. Approve
them first, or keep the hub on v9. While results wait, Roll back lists "N
results wait for approval (v8.4.0 has no vetting: they and every new result
would go out unchecked)" with the busy work, and asks "Roll back anyway".

**Once, before installing v9.0.0: copy the new updater to ASAPSV1.** The
updater is not deployed by a release tag (it lives outside
`C:\ASAPApps\gc\releases\`).

1. Copy coa-reviewer's `deploy/updater/updater.py` (its `main`, with the
   rollback change merged) to `C:\ASAPApps\updater\updater.py`. Keep the
   old file as `updater.py.bak`.
2. Restart the updater's scheduled task (Task Scheduler: End, then Run) so it
   loads the new file.
3. Check it works: within a minute `C:\ASAPApps\gc\data\releases.json`
   appears, and its `written_at` changes every ~20 s:

   ```
   type C:\ASAPApps\gc\data\releases.json
   ```

   `current` is the running version and `previous` the one Roll back would go
   to (`null` until an older release is installed). `updater.log` shows no
   new errors. From the first switch after the copy the updater also keeps
   `C:\ASAPApps\gc\data\release-history.json`: the releases that ran,
   newest last.

**COA Reviewer is unaffected.** It never asks for a rollback; its Restart and
its updates work as before, and `C:\ASAPApps\coa\data\releases.json` is
one more small file in its data folder.

Until the new updater is in place the button stays greyed out and says "The
server's updater can't roll back from here yet (it needs the v9 copy, see
DEPLOY.md)." The hub never sends a request without a fresh `releases.json`,
and withdraws one nobody answers within a minute (the updater stopped, or
busy installing an update); nothing changes then.

**Where it goes.** To the most recent release that actually ran before the
running one and is older than it (the updater's `release-history.json`,
which every successful switch adds to), if it is still installed and not
held. A release that was staged but never ran is never the target, and
neither is a newer one, even one that ran last (after GitHub's latest moved
back, or a `switch --force` to an older release). Until the history has
such an entry (the first switches after the updater copy), it goes to the
newest installed version older than the running one that isn't held.

**What it does not do.** It goes back one release at a time. To go
forward again, release a new version, or on ASAPSV1 run
`updater.py switch --app gc --tag vX.Y.Z` (that also lifts the hold). Until
then the older hub's Restart may offer "Restart & install" of the held
version: the updater refuses it and the hub restarts as it is. Rolling back to
a version before v9.0.0 also takes the button away (that version doesn't have
it); the command line still works.

## ChemStation bridge and sequences (v9.0)

v9.0.0 lets the hub read each GC's ChemStation and, once a GC's run setup
checklist is done, run sequences on it one vial at a time. Nothing controls a
GC after the upgrade: control is off on every GC until its checklist (Run
setup page) is finished, and the PC's own **Allow remote control** is off.

**v9.0.1: the bridge is locked off.** Phase 0 on GC-2 (Dec 3) found that
reading ChemStation over DDE crashes it ([Phase 0](#phase-0-on-a-gc-pc-once-per-gc-with-chemstation-idle),
below). Until a later, supervised phase 0 proves a safe way to read it:

- Run setup item 1 (**Bridge on**) is greyed out and says why; the hub
  refuses `bridge_enabled: true` and any DDE service name. At every start
  it stores each GC's saved bridge setting off (no DDE service), with an
  entry in the GC's activity, and it tells every GC's agent "off", even a
  GC whose run setup was never saved.
- The agents (which update themselves within the hour) never start the
  bridge, whatever `agent.json` says, and write `chemstation.enabled` false
  (no DDE service) into their own `agent.json`; their DDE code refuses
  before it starts. The GC PC's tray shows no ChemStation status, and the
  run page's ChemStation line gives the reason.
- Nothing else changes: vetting, building sequences, the QC check of every
  QC result, alerts and results work as in v9.0.0. Nothing ran a GC remotely
  in v9.0.0 either.
- **Rolling back to v9.0.0** (Admin · Server > Roll back) lists "v9.0.0 has
  no bridge lock" and needs **Roll back anyway**, so it stays possible in an
  emergency. v9.0.0 then starts with every GC's bridge off: the hub's saved
  settings were stored off, and each GC PC's `agent.json` has
  `chemstation.enabled` false, so the GC PCs, which follow the hub back,
  start with it off too. But v9.0.0 has no lock: anyone could switch the
  bridge back on in Run setup, and that crashed ChemStation. Don't, and
  upgrade again as soon as you can. (Rolling back further, to v8.x, is as
  before: v8.x has no bridge.)

**In v9.0.0 remote control can't be switched on at all.** Checklist step 9
(each control tried once) waits for the phase 0 check at each GC PC (below),
and a v9.0.x update turns on **Run vial** and **Abort**. Until then the hub
reads each GC, keeps the timeline and checks every QC, but starts no vial.

**Before the upgrade:** copy the new updater to ASAPSV1 once, as
[Roll back from the browser (v9.0.0)](#roll-back-from-the-browser-v900)
says. Without it the hub still upgrades and runs; only the Roll back button
stays greyed out.

**On the upgrade:** the database is migrated to schema v5 (new tables and
columns, nothing existing changed) after a copy to
`data\backups\pre-migrate-4-<time>.db`. The agents update themselves within
the hour. Rolling back to v8.4.0 (the Roll back button, or
`updater.py rollback --app gc`) is safe for the database, **but not while
results wait for approval**: v8.4.0 has no vetting gate, so every new result
goes out unchecked and held ones go out on a reprocess, a Write fresh or a
QBench upload ([LEM down: results wait for approval](#lem-down-results-wait-for-approval-vetting)).
Approve them first, or stay on v9. A GC mid-sequence
stops after its current run, because the old hub never says "go" (and its
answer ends the GC's lease, below). After a rollback, v8.4.0's **Purge**
refuses the v5 database (it finds tables it doesn't know that refer to
samples); upgrade again before purging.

**When the hub can't be reached** (the server down, the network out) while
a sequence runs, the GC runs on through the runs the hub already approved,
up to and including the next QC, then waits for the hub to judge that QC.
No customer sample starts after a QC nobody has judged. Results wait on the
PC and are sent when the hub is back; the PC sends no phone alerts.

### Phase 0 on a GC PC (once per GC, with ChemStation idle)

**What phase 0 found on GC-2 (2026-12-03).** v9.0.0's probe connected to
ChemStation over DDE; its first request timed out and ChemStation
(ChemMain.exe) died with an access violation. It happened twice (10:41 and
11:00), with ChemStation open and idle. Other findings:

- The DDE service name is not in `win.ini`: it is in
  `C:\Windows\ChemStation.ini` (`[PCS,1]`, `_DDEOnLine`), and it changes every
  time ChemStation starts (`hpcore12856`, then `hpcore23360`).
- GC-2's ChemStation calls the instrument **D7096**; B.04.03-SP1, Agilent
  6890. Data, methods and sequences are under `C:\Chem32\1\`; each run's
  `.CDF` is written inside its `.D` folder about 2 minutes after the run's
  report (about 13 minutes after injection).
- While idle and ready, ChemStation sits in **PRERUN**, not STANDBY. The
  bridge's run rules assume STANDBY; they must change before it is unlocked.

**Never run an older agent's probe** (v9.0.0's `gc_agent\chemstation\probe.py`,
from any version folder older than v9.0.1): it opens DDE and crashed
ChemStation on GC-2. Check `current.txt` first.

1. On the GC PC, open a Command Prompt in the agent's running version
   (`%LOCALAPPDATA%\ASAPLabs\gc-agent\versions\<the version in current.txt>`,
   v9.0.1 or later) and run `python -m gc_agent.chemstation.probe`, with the
   Python that runs the agent (the `python.exe` beside the `pythonw.exe`
   named in `agent.json`). **Since v9.0.1 it only reads two files**,
   `win.ini` and `C:\Windows\ChemStation.ini`; it never talks to ChemStation,
   and no option makes it. `--win-ini` and `--chemstation-ini` read other
   copies.
2. Read the report. For each `[PCS,n]` section of each file it lists
   `_DDEOnLine` (the DDE service name), `InstName` (ChemStation's name for
   the instrument), the sequence, method and data folders and `REV`, then
   says the DDE requests are disabled. Send it to whoever maintains the hub.
   The vial variable and the abort command (spec §21, questions 2 and 3)
   wait for a safe way to read ChemStation; until then **Run vial** and
   **Abort** refuse with "not confirmed on this ChemStation yet (phase 0)",
   run setup item 9 shows "Blocked by phase 0", and remote control can't be
   turned on.

### Reading ChemStation's log (v9.1)

v9.1 shows each GC's state without asking ChemStation anything: the GC PC's
agent reads the log ChemStation already writes,
`<_INSTPATH$>TEMP\HPCORELOG-ONLINE.TXT` (`_INSTPATH$` from
`C:\Windows\ChemStation.ini`, `[PCS,1]`; `C:\Chem32\1\` on GC-2, which is
also the fallback). **Nothing is ever sent to ChemStation**: no DDE, no
messages, no macros. The agent opens the file for each read (with sharing
that lets ChemStation rename it at 100 MB), reads at most 2 MB every 2 s and
closes it, and every 30 s it looks for `ChemMain.exe` in the process list
(it never opens the process). Remote control stays off: run vial, abort and
run setup item 9 stay locked as in v9.0.1.

**Turning it on, per GC** (admin): Instruments > the GC > Setup, part 2
(Live status and alerts), **Read ChemStation's log**, switch it on. The hub sends it to the GC PC at
its next check-in (agent v9.1 or later; the agents update themselves within
the hour), and the step is done once a fresh report says the agent reads the
log. The step says why when it isn't: waiting for the agent, an old agent,
"ChemStation's log isn't there" (wrong folder, or a ChemStation that doesn't
write it: **GC-1 may not have this log**; then its line says so and nothing
else changes) or "ChemStation is not running".

**What the lab then sees:**
- The run page's ChemStation line: the state from the log, **Ready** when
  ChemStation sits in PRERUN with no sequence, the method and how long.
- Alerts (Settings > Alerts, a switch each): **stuck** during ChemStation's
  own sequence (RUN over 25 min, POSTRUN over 10, NOTREADY over 15, PRERUN
  over the GC's "Stuck after" minutes; never while idle); **a run stopped by
  an instrument error** (with its vial, and whether the sequence stopped;
  a run someone stopped at the PC is in the timeline, with no alert);
  ChemStation in ERROR for over a minute; **ChemStation crashed** (when
  ChemMain.exe is gone the agent lists, and only lists, Windows' crash
  report folders, WER's `ReportArchive` and `ReportQueue` under
  `%ProgramData%`, for a new `AppCrash_ChemMain.exe_*` report), **closed
  unexpectedly** (all urgent) and ChemStation closed (default).
- **The GC's methods** (v9.3): the agent also lists ChemStation's method
  folder (`_METHPATH$` from the same `[PCS,n]` section of ChemStation.ini,
  else `<_INSTPATH$>METHODS\`; a folder listing, nothing opened), at start and
  every 10 minutes, so the setup page's **Default method** and the run
  builder's method choices fill without DDE. A folder it can't read is
  retried every 30 s and logged once.
- **The tray** (v9.3): while remote control is locked the GC PC's tray shows
  **Remote control: locked (not available yet)**, greyed out, where **Allow
  remote control** will be.

**Checking it at the GC PC (read-only):** in a Command Prompt in the agent's
running version folder, with the agent's Python,
`python -B -m gc_agent.chemstation.corelog --now` prints what the agent
would report now; `python -B -m gc_agent.chemstation.corelog --replay
<copy of HPCORELOG-ONLINE.TXT> <copies of its .bak files> --events` replays
saved logs and prints every stuck, error and closed event the rules would
raise (`--from`/`--to` for a window, without `--events` the whole state
timeline). It never writes anything (`-B`: no `.pyc` either).

**Rolling back to v9.0.x** is safe: v9.0.x hubs drop the saved
`log_bridge`, v9.0.x agents ignore `chemstation.log_enabled`, and a v9.1
agent told nothing about the log by an older hub stops reading it.

### Remote control through the GC Hub macro (v9.5)

v9.5 controls a GC through the **GC Hub macro**, a small ChemStation macro
(`gchub.mac`) that runs inside ChemStation in a command processor of its own
and takes the agent's commands from files in the agent's folder
(`%LOCALAPPDATA%\ASAPLabs\gc-agent\cs-mailbox`). Nothing types into
ChemStation's windows any more (v9.4's command-line route is gone) and DDE
stays locked for good. Spec §28. Everything below about blocks, the four
steps and the lab's table (v9.4's section) is unchanged; only how a command
reaches ChemStation changed.

**Installing the macro (once per GC, ChemStation idle, someone at the PC).**
Either way the GC PC finds ChemStation by itself (ChemStation.ini, win.ini,
the running ChemStation, `C:\Chem32\CORE`), shows what it found and what it
would change first, and refuses with the reason rather than guess (no
ChemStation, two installs, a `user.mac` that isn't plain text, a CORE folder
it can't write: then an administrator runs the install, or gives the GC PC's
user write access to CORE).

Installing is **off on every GC until an admin turns on "Allow installing
the GC Hub macro on GC-x"** (Setup part 3, beside the Install button;
`cs_settings.macro_install_allowed`, sent to the GC PC in `cs_config`).
While it's off the hub refuses Install and the tray hides Install and
Remove.

- **From the hub:** Instruments > the GC > Setup, part 3 ("Run from the
  hub"; it opens by itself when the macro is what's missing). **Check GC-x
  first** asks the GC PC what installing would change (its words show on the
  page). **Install on GC-x** (admin password) is enabled only with the switch
  on and a check from the last 15 minutes that said it can install. The GC
  PC then shows a **Yes/No box on its screen** with the check's words ("GC Hub
  wants to change ChemStation on this PC: ..."): only Yes installs; No, no
  answer in 5 minutes, or nobody signed in (a locked PC) changes nothing, and
  the page says which. Allow remote control must be on in the tray too, but
  it is no proof that someone is there (it stays on in production and
  carries over from v9.4), which is why the PC asks.
- **At the PC:** the agent's tray icon, **Install the GC Hub macro into
  ChemStation…** (shown only where installing is allowed). A dialog says in
  plain words what will change; OK installs, and a second dialog gives the
  result.

Either way, `user.mac` is read again right before it is written: if anyone
changed it while the question was on screen, nothing is written ("user.mac
changed since the check: check again"). Turning the switch on or off is in
the GC's event history (who, when) and the Activity feed. The tray's
**Remove the GC Hub macro** shows whenever the macro is installed, switch or
not (removing is the safe direction).

What changes: `user.mac` in ChemStation's CORE folder is copied first
(`user.mac.gchub-<time>.bak`, never over an earlier copy), then a marked
block (`! --- GC Hub (do not edit) ---` … `! --- end GC Hub ---`) is added
after its existing lines; every existing byte stays (GC-2's `Macro
"AsapAIA.mac"` line, the CDF export, stays first), and `gchub.mac` is
written beside it. Installing again changes nothing (or updates `gchub.mac`
to the agent's version). **Then restart ChemStation once**, when no run is
going: the block starts the macro at every ChemStation start from then on.
The block can't stop ChemStation from starting (it only prints a line if the
macro can't start). **Don't look for the macro on the message line at
start-up:** on B.04.03 it goes "Loading Macros from …STARTUP.MCX", "Loading
Method …", "Loading most recently used Menu and View…" and ends on "Welcome to
GC ChemStation.", which covers the AsapAIA line and the macro's own line
alike (GC-2, Part B). The proof is the heartbeat, about 20 s after
ChemStation opens: the tray, Setup part 3 ("GC Hub macro on GC-x: running")
or `macroprobe --status` ("kind installed"). If it never starts, typing
`GCHubStart` in ChemStation's command line (no run going) starts it or says
why not. Right after start-up ChemStation's processor list is shorter (CP,
CP2, CP3, CpPluginServ, CPRCAdapter, CPRC, CPBatch, CPBatchDraw, GCHUB);
GCGUI, AE_CP, AEQ_CP and CPNavTable come later, and nothing needs them.

**Removing the macro:** the tray's **Remove the GC Hub macro** (asks first):
a backup of `user.mac`, then only the marked block and `gchub.mac` go;
restart ChemStation once. At a Command Prompt (the agent's folder, its
Python): `python -B -m gc_agent.chemstation.macroprobe --uninstall
--yes-install-into-chemstation`.

**The macro's state** shows in the tray ("ChemStation macro: running",
"installed, restart ChemStation once", "not installed in ChemStation", …),
on Setup part 3 ("GC Hub macro on GC-x: …") and in the heartbeat block
(`macro`, `macro_detail`, `macro_version`).

**What unlocks control on a GC:** (a) the macro runs (the GC PC's report,
fresh) and (b) the four steps below, done from Setup part 3 over the macro
(again on a GC that did them in v9.4: those proved the command line, not the
macro).
Then **Remote control on**, with Allow remote control on at the PC. While
locked, part 3 says the real reason and links its entry on the Help page
(**Why is remote control locked?**, `/help#remote-control`: not installed;
installed but ChemStation not restarted; ChemStation closed; an offline
ChemStation session; the macro stopped (its own words why) or not
answering; the GC PC not reporting (its agent updating, say); Allow remote
control off; an agent older than v9.5; why not DDE). The tray's **Why is
remote control locked?** opens the same entry.

**Phase 0's settings** (Setup part 3, "Phase 0 settings"; sent to the GC PC
at its next check-in). Phase 0 on GC-2 decides them; until it does, keep the
safe defaults. Each of the four steps keeps the values it was done with;
changing one afterwards asks for the four steps again.

- **Where the macro runs commands** (`macro_mode`): `cp` (default) runs each
  command in ChemStation's own processor, as if typed, only after a no-op
  there answered (no dialog open), and withdraws one not started within 30 s;
  `direct` runs it in the macro's own processor.
- **Check first that no dialog holds ChemStation** (`macro_cp_guard`, on by
  default): the no-op before each table write and `RunSequence` (the
  readiness check's "no dialog"); in `direct` mode also before every command
  file that holds a command. `StartSequenceAllowed()` is checked always.
- **The command files' encoding** (`macro_cmd_encoding`, `utf-16-le` by
  default): GC-2's ChemStation (B.04.03 SP1) writes its files in UTF-16 LE
  with a BOM; whether its `Input #` reads ANSI files isn't known. `ansi` only
  if phase 0 shows it does (macroprobe `--encoding ansi`).

**What ChemStation does with the mailbox (phase 0 on GC-2):** it writes
UTF-16 LE with a BOM and names the files it makes in capitals
(`HEARTBEAT.TXT`, `STOPPED.TXT`, `CMD-000007.DONE`); the agent reads any
encoding and matches names in any case. `Val$` prints six significant
digits, so the macro writes times with every digit. The macro never deletes
a file while it runs (ChemStation echoes every `Delete` on its message line);
it renames, and the agent clears what it renamed. `agent.lock` in the mailbox
keeps the agent and the phase-0 tool from writing at once. Typing
`GCHubStop` in ChemStation's command line first says "GC Hub macro
stopping - typed at the PC", then writes `stop-pc.txt` and says so (or which
step failed, with ChemStation's words); the loop ends within 2 s. ChemStation
compares only inside `If`/`While`, so the agent's reads compare through the
macro's `GCHubEq`, and each answer line is one string (numbers with every
digit). A line ChemStation refuses or that errors leaves "GC Hub - ChemStation
refused a remote command - the hub has the details" on the message line.
Before any table write and before RunSequence the agent also reads
ChemStation's windows (read only): with a window such as Sequence Table or
Sample Info open at the PC it refuses, naming the window ("close it
first"). A command file the macro took but didn't answer in time says the
heartbeat's age and how far the answer got, and waits a minute more for it;
a read is tried once more, a command never.

**For diagnosis at the GC PC:** `python -B -m gc_agent.chemstation.macroprobe`
(`--locate`, `--status`, `--ping`, `--read-shapes`, `--ready`, `--windows`, `--read-table`,
`--bench` (v9.5.2, read only, idle GC: files of 25, 75 and 150 reads timed whole and refused by
the macro's check, so it prints where a read line's time goes); the table steps
with `--i-am-at-the-pc`; the phase-0 handoff lists them).

**v9.5.2's macro** checks a file of reads once (the heartbeat says `skip,qonce`): after updating,
Install on GC-x again from Setup part 3 (or the tray) and restart ChemStation once. An older
macro keeps working (it checks every read twice); `--bench` says which one it measured. `--stop-macro`
refuses while ChemStation's log shows a sequence on: the hub's block stops by
itself at its QC, and Abort or Pause on the run page stop it sooner.

**Rolling back:** to v9.4 (hub and agent): the macro stays installed and
harmless (it only reads its mailbox); remove it from the tray first if v9.4
should type into the command line again. **Never roll back while a hub
sequence is running on a GC that runs the macro**: finish or cancel it
first (ChemStation stops by itself at the block's QC, but the v9.4 side
can't follow the macro's block). A v9.4 hub sees a v9.5 agent's block
without `cmdline` and keeps control locked; its Setup page then says the
agent "hasn't looked for it (it needs agent v9.4 or later)", which is
misleading: the agent is newer, not older. The hub's `macro_mode`,
`macro_cp_guard`, `macro_cmd_encoding` and `macro_install_allowed` are
dropped by v9.4 (`from_row` keeps known keys only).

### Remote control: blocks and the four steps (v9.4)

v9.4 brought remote control of a GC in blocks, never over DDE (DDE stays
locked: `cs_rules` and `chemstation.rules.BRIDGE_LOCKED` and their refusals
are unchanged), through ChemStation's command line, proved on GC-2 on
2026-12-04 (spec §27). v9.5 runs all of it over the GC Hub macro instead
(above).

**How the GC PC sends a command** (v9.4 typed into the command line; since
v9.5 the GC Hub macro carries every command and readback: next section).
Every command is built by `cmdbuild` from checked fields and checked again
against its grammar; there is no command for saving a sequence or a method.

**Blocks.** ChemStation's table only ever holds a block: the hub's next runs
up to and including the next QC. ChemStation stops by itself after the QC;
the next block is written only after the hub's QC check passes, so nothing
runs past an unjudged QC even with the GC PC or the hub down. Before
writing and before every `RunSequence` the agent checks: no dialog in front
of ChemStation's window, the window's title names the GC's ChemStation name,
ChemStation's own answers `StartSequenceAllowed()` 1, `_SequenceOn` 0 and
`ACQSTATUS$` idle, the log idle, and `SeqTable2` (the second injector's
table) empty. The hub's Pause is `PauseSequence` and then `StopMethod` once
the run in progress ended (between runs: `StopMethod` at once); Abort
(`StopMethod`) only while ChemStation runs a block of the hub's, during a
run or between its runs, with control unlocked and allowed at the PC.

**ChemStation's table is the hub's only while it runs a block.** The agent
writes a block only into an **empty** table or one that reads back as
exactly the last block it wrote; anything else (the lab's own sequence
loaded at the PC) refuses the go run ("someone's sequence is in
ChemStation's table"): the hub pauses the sequence and alerts. **So before
the hub's first block on a GC, empty ChemStation's sequence table at the PC**
(after the four steps it holds the lab's table again). When a block ends
(its QC, a pause, an abort) the agent empties the table (`DelTabRow`, read
back as 0 rows; only if ChemStation still says no sequence is on, right
before), so pressing Run at the PC can't run it again; a table
edited at the PC is left for the person. `StopMethod` that the log doesn't
show taking is typed again after 2 minutes, 3 times at most; then the run
is reported unknown (the hub pauses and alerts), nothing more is typed, and
the agent's self-update is not held up. GC-2 logs an edit collision at the
start of most sequences, so the agent counts only collisions after the
sequence shows on as someone editing the block.

**What unlocks control on a GC:** (a) a way to send commands (v9.4: the
command line found; since v9.5 the GC Hub macro running, above) and (b) the
four steps below, each recorded
only from the agent's own report (who sent it, when; 3 and 4 with who was at
the GC). Then **Remote control on** as before.

**The four steps, from the hub** (Instruments > the GC > Setup, part 3, "The
four remote-control steps, with someone at the GC"; admin password). Each is a
control request (the hub sends fields, never command text); the GC PC
refuses it unless Allow remote control is on at the PC, the macro runs,
no hub sequence is on for the GC and ChemStation's log shows the GC idle (no
sequence, an idle state; a state the log hasn't shown yet is not idle), the
read too; writing and running need the readiness above. The answer shows on
the page.

A step the GC PC took but never finished (its agent restarted) ends on the
page as failed, "unknown", after its time (step 3: 4 h, step 4: 2 h, the
others 30 min), so the buttons are never greyed out for good; the restarted
agent also reports it at once.

1. **Read ChemStation's sequence table**: changes nothing, but it is not one
   command: tens to hundreds of readbacks (since v9.5 in command files of at
   most 100 lines each), so only on an idle GC. Every column (`NumberOfCol`,
   `TabColName$`, `TabColType`) and row comes back.
2. **Write a 2-line test table (doesn't run it)**: vial 1 Blank, vial 2 the
   QC sample, data files `GCHUB_<yymmddHHMMSS>_1`/`_2`, read back and
   compared. First the agent keeps the lab's table, complete (every column)
   and exact (ChemStation compares each number), in a new file
   `%LOCALAPPDATA%\ASAPLabs\gc-agent\cs-table-backups\lab-table-<time>.json`
   (all kept). A link or internal column, or a value it can't type back
   exactly, stops the write; so does a kept table not yet put back.
3. **Run the 2-line test table** (someone at the GC, vials 1 and 2 loaded,
   named on the page): new data-file names for this run, then `RunSequence`;
   done when the log shows both vials injected and the sequence off by
   itself. The answer says whether ChemStation logged an edit-collision line
   as it started and whether its log named the table's data files (if not,
   the hub's runs would be linked by name and time).
4. **Start it again and abort it during the blank** (someone at the GC):
   new data-file names (never step 3's), `RunSequence`, then `StopMethod`
   once the log shows vial 1 injected; done when the log shows the sequence
   off with vial 2 never injected. Then the lab's table is written back and
   checked the same way.

**Put the lab's table back** does that at any time, but only over the test
table (never over a sequence loaded at the PC since) and only once per kept
copy; otherwise it says "the lab's table wasn't put back: ChemStation's
table has changed since the test table was written", the GC PC shows the
same on Setup part 3, and the kept copy stays in its folder. The GC PC also puts it back by itself, once ChemStation is idle and
remote control is on, after a test run that didn't start, timed out or
failed, or couldn't type `StopMethod`, and when its agent restarts with a
kept copy not put back (then do step 2 again before step 3). The test table replaces
only the table in ChemStation's memory and nothing saves a sequence file, so
the lab's sequence file on disk (`DEF_GC1.S` on GC-2) is never changed;
loading it again in ChemStation also restores the table.

**The column names** are not assumed: GC-2's `DEF_GC1.S` header lists
`DataFilename` and `InjVial`; the hub's fields go into Vial, SampleName,
Method (without `.M`), `DataFilename` (or `DataFile`), `InjVial` (or `Inj`,
set to 1) and `Comment` when present. SampleType is never written.

**For diagnosis at the GC PC** (a Command Prompt in the agent's running
version folder, with the agent's Python): since v9.5,
`python -B -m gc_agent.chemstation.macroprobe` (above; v9.4's
`gc_agent.chemstation.cmdline` is gone).

**Rolling back to v9.3** locks control again (a v9.3 hub never unlocks
it); a block ChemStation is running stops by itself at its QC. The v9.4
step records (`cs_steps:<id>` in `settings_kv`, checklist items 91-94; v9.5
records the macro's steps afresh as 95-98, and v9.4's don't count for it) are
ignored by v9.3.

### Real-PC check of the agent (the agent's tests on a GC PC)

The agent's own test suite can run on a GC PC to check the agent there
(Windows, the PC's Python). It is **read-only toward ChemStation**: every
test reads fixtures and temporary copies only, never `C:\Chem32` or the
real `win.ini`/`ChemStation.ini` (the suite points those at an empty temp
folder and refuses to open anything under `C:\Chem32`), and on a PC where
ChemStation is installed the tests that would open a real DDE conversation
skip, saying why (a DDE connect broadcasts to every window, ChemStation's
included, and reading ChemStation over DDE crashed it on GC-2).
`GC_ALLOW_DDE_TESTS=1` lets those run: never set it on a GC PC. Since v9.5
nothing in the agent types into ChemStation's windows at all, and the tests
run the GC Hub macro in an interpreter over a fake ChemStation, with its
mailbox in a temp folder: never the real ChemStation.

1. Copy a checkout of the release (or branch) to a folder of its own, not
   the agent's version folder, and make a venv there with the PC's Python:
   `python -m venv .venv`, then
   `.venv\Scripts\python -m pip install pytest pystray Pillow pytest-timeout`
   (`pytest-timeout` is optional; without it drop `--timeout=90`).
2. From that folder:
   `.venv\Scripts\python -m pytest tests\agent -q -rs -p no:cacheprovider --timeout=90`
   (90 s per test; the suite takes a few minutes). `-p no:cacheprovider`
   keeps pytest from writing `.pytest_cache`.
3. Optional, v9.1: to replay the GC's own six months of ChemStation log
   through the stuck rules, copy `C:\Chem32\1\TEMP\HPCORELOG-ONLINE.TXT` and
   its `.bak*` files into another folder (a copy: the test refuses a folder
   under `C:\Chem32`) and set `GC_CORELOG_DIR` to it for step 2.

### The hook macro (optional, read-only)

`gc_agent\chemstation\hooks\asap_hooks.mac` (in the agent's version folder)
adds one log line per run start, run end, method load and ChemStation close
to `cs_events.log` in the agent's folder (`%LOCALAPPDATA%\ASAPLabs\gc-agent\`).
The agent reads it if it is there and works without it. To install, at the
GC PC:

1. Copy the file into ChemStation's `CORE` folder.
2. In the copy, set `ASAP_LogFile$` to the full path of `cs_events.log` for
   the Windows user the agent runs as (ChemStation macros don't expand
   `%LOCALAPPDATA%`), e.g.
   `C:\Users\<user>\AppData\Local\ASAPLabs\gc-agent\cs_events.log`.
3. Add the line `MACRO "asap_hooks.mac", GO` to ChemStation's `user.mac`,
   then restart ChemStation.

Remove that line to uninstall. The hook names and file syntax are checked in
phase 0 on GC-2 before anyone relies on the macro.

### Setup, per GC (Instruments > GC > Setup; v9.2)

Since v9.2 each GC has **one Setup page**, `/setup?instrument=<id>`, in three
parts; the GC's page has one Setup card listing them, with **Continue setup**
(to the next step) or **Open setup**. The run setup checklist of v9.0-v9.1 is
parts 2 and 3; its old address, `/instruments/<id>/run-setup`, opens part 2.
Counts only include what can be done now. The rules behind each step are
unchanged (the run setup item numbers below are the ones the run page's gate
names).

**1. Results** (`#results`): the eight setup steps (create, correction
factors, installer, check-in, calibration, method, results file and go live,
first result), as before.

**2. Live status and alerts** (`#live`; opens once the agent has checked in):

- **Read ChemStation's log** (run setup item 1; admin): the switch. Item 1
  was **Bridge on**, **Locked off in v9.0.1** (above); while the DDE bridge is
  locked it is the log reader:
  [Reading ChemStation's log (v9.1)](#reading-chemstations-log-v91).
- **ChemStation's log found** (item 2, shown without the name match):
  automatic, a few seconds after the GC PC finds the log.
- **Status shows right** (item 3): automatic, a few minutes after the next run
  on the GC finishes (any run; the QC sample is a good choice). The step says
  what ChemStation says right now.
- **QC check paired with LEM** (item 5): first pick the GC's LEM machine (Edit
  details), then, if the hub asks, pair each of LEM's QC tests with its result
  column here (Save columns); it ticks once a QC that LEM and the hub both have
  matches.
- **Alerts set up** (item 6; anyone signed in): turn alerts on for this
  computer or phone in **Settings → Alerts**, then **Send test**. It ticks
  once one device has alerts on and a test reached it
  ([Alerts](#alerts-web-push-since-v93)).

**3. Run from the hub** (`#control`): while remote control is locked it says
**Not available yet** with the reason, stays folded and is never counted. Its
steps can still be filled in:

- **Tray and vials** (item 4; admin): tray size, Blank / QC / CAL vials, the
  CAL name ChemStation will use, the default method.
- **ChemStation's name for the GC matches the hub's** (part of item 2): the
  page offers "Use '<name>'" when they differ; the PC refuses every vial until
  they match. Only starting vials needs it, so part 2 doesn't wait for it, but
  remote control still does.
- **A week of runs watched** (item 7; admin tick): compare the hub's timeline
  with ChemStation's logbook.
- **Allowed at the PC** (item 8): at the GC PC, tray icon > **Allow remote
  control**. Turning it off there stops control at once.
- **Each control tried once** (item 9; admin tick): with someone at the PC and
  a blank vial, open the 60-minute trial and try load method, run vial, pause
  before next, and abort. Blocked by phase 0 (above).
- **Remote control on** (item 10; admin): the switch unlocks when items 1–9
  are done.

Any of items 1, 2 (the name match included), 3, 5 or 8 failing later takes
control away at once; the run page names the step and links to it.

### The QC check

Every QC is judged against LEM's limits as soon as its result is final. A
sequence needs a QC before its first sample, and a sample runs only after
the QC before it passed. A failed QC holds the next vial, pauses the
sequence, turns on **QC only** and sends an urgent alert; a QC run can't be
skipped or passed by hand (re-run it, or treat it as failed). A person ends
QC only after a batch of QCs all passed.

### Alerts (Web Push, since v9.3)

Alerts show as the browser's own notifications on every computer or phone
that turned them on, **even with no hub tab open** (the browser only has to
be running; on a phone, nothing has to be open). ntfy is gone: the ntfy app
and its topic get nothing from v9.3 on. Alert text never contains customer
names or Lab IDs. Which alerts are sent (the switches) is still admin-only,
in **Settings → Alerts → Which alerts**; every device gets every alert that
is switched on.

**Turning alerts on for a device** (anyone signed in, for the device they
are using): open the hub at **https://gc.asaplabs.net**, go to **Settings →
Alerts**, turn on **Alerts on this computer/phone**, allow notifications when
the browser asks, then press **Send a test to this device**. The test should
show within a few seconds (at most one test per device every 15 seconds,
and 10 an hour per person). **Your devices** lists them (rename, last alert,
last error, remove). On a **shared computer** the line says whose alerts are
on ("On (turned on by Sam P)"); **Make it mine** asks first, naming them
(every device gets every alert either way; only who manages it changes).

- **Computers:** Chrome or Edge on Windows or a Mac. Alerts arrive whenever
  the browser runs (Chrome keeps running in the background on Windows unless
  that is turned off in its settings). Windows' **Focus assist / Do not
  disturb** hides them; Windows **Settings → System → Notifications** must
  allow Chrome (or Edge).
- **Android:** Chrome, the same steps.
- **iPhone or iPad (iOS 16.4 or later):** push works only for a hub added to
  the Home Screen. In **Safari**, open https://gc.asaplabs.net, tap **Share →
  Add to Home Screen**, open **GC Hub** from the Home Screen, sign in there
  (it keeps its own sign-in), then turn alerts on in Settings → Alerts. The
  page says so when it is opened in Safari instead.
- **Not on the LAN address:** browsers allow push only on a secure address,
  so `http://asapsv1:5560` can't turn alerts on; the page says "Open
  https://gc.asaplabs.net to turn on alerts" and links there.
- **Blocked:** if notifications were refused once, Chrome won't ask again;
  the page says how to allow them (the icon left of the address → Site
  settings → Notifications → Allow) and then reload.
- **On your phone too:** Settings → Alerts → "Turn alerts on for your phone
  too" has a QR code that opens the page on the phone.

**What the hub keeps.** A key pair made once (the private key stays in the
store, never shown or logged; the diagnostics bundle drops it) and one row
per device: who turned it on, its name, when it last got an alert, its last
error. A device whose push service answers that the subscription is gone
(HTTP 404/410: the browser was reset, the app removed, alerts turned off in
the browser) is removed by itself; other failures are retried at 30 s, 2 min,
10 min and 30 min, then one hub notification names the device. An admin sees
and can remove every device (**Every device**, admin password). The hub
needs outbound https to the push services, and sends only to them:
`fcm.googleapis.com` (Chrome, Android), `*.notify.windows.com` (Edge),
`web.push.apple.com` (Safari, iPhone) and `*.push.services.mozilla.com`
(Firefox). Any other address a browser hands it is refused when the device
is turned on and again at every send, and so is a push service's name that
resolves to a LAN, loopback or other non-public address. `GC_PUSH_OFFLINE=1`
turns every send off (the test suite sets it; never set it on ASAPSV1:
every alert and test would fail with "sending is off on this hub").

**Roll back to v9.2:** v9.2 starts on this database and sends with its own
ntfy settings, which v9.3 left as they were (the per-alert switches were
copied from them once, and changes made in v9.3 are not copied back).
**One privacy cost:** v9.2's diagnostics bundle doesn't know the new
`push_subscriptions` table, so a bundle made on v9.2 after a rollback
carries, in its database copy, every device's push address (a secret URL)
and its keys, with who turned it on. The hub's private key is still dropped
(its name is a secret key name to v9.2 too), so nobody can send to those
devices with the bundle alone; still, treat such a bundle like a password,
or have an admin remove every device (Settings → Alerts → Every device)
before rolling back.

### LEM down: results wait for approval (vetting)

LEM reads each GC's results file and is where the lab sees whether the QC is
in. **While LEM isn't reading a GC, the hub holds that GC's new results**:
it keeps receiving and processing every CDF as normal, but a result made
final then goes to neither the results file nor QBench until a person
approves it on the **Vetting** page (`/vetting`: always in the sidebar,
"Vetting · N waiting" while anything waits; each GC's pages show "Vetting
on", and the alert opens it). This also holds results the v1 history import
brings in while vetting is on.

- **On, by itself:** the hub asks LEM every minute. Vetting turns on for a GC
  when LEM's machine for it has not checked in (`last_poll`) for more than 30
  minutes, or when for 30 minutes LEM can't be reached, doesn't list that
  machine, or lists it with no check-in. LEM's `live` flag is not used (it is
  false on every machine while LEM's live road is dark, and a flag that comes
  and goes would switch vetting on and off). Results that went out between
  LEM stopping and the hub noticing are listed on the page ("went out before
  vetting turned on"); they can't be pulled back.
- **Off, by itself:** only when the machine's check-in is at most 5 minutes
  old **and** nothing of that GC waits; in between (5 to 30 minutes) nothing
  changes, so a slow module can't switch vetting on and off. Vetting a person
  turned on is never turned off by itself.
- **By hand:** an admin turns it on (with a reason) or off for a GC on the
  Vetting page, the GC's instrument page or its Setup page (admin
  password). Turning it off approves nothing: what waits still waits. A
  hand-made off stays off until the hub sees LEM reading that GC again.
- Every on/off is in the GC's Activity. Every change of state sends its alert
  ("GC-2: LEM isn't reading it. New results wait for approval in the hub.");
  only the same alert again for that GC within 30 minutes is not sent.

**How to approve.** On the Vetting page each GC's waiting results are in
batches: the results covered by one QC run (the nearest QC before them on
that GC), whether the GC ran a hub sequence or a sequence started at
ChemStation. Each batch shows that QC's result, its cuts against LEM's limits
and the hub's verdict. Check them, then **Approve batch** (or **Approve** one
result): write why they can go out (3 to 500 characters) and confirm. **No
admin password:** the approval is kept in the name of the account you are
signed in with, with the time and your comment, and each sample's page shows
it. The admin break-glass sign-in can't approve; sign in with your own
account. If the batch's QC failed or wasn't judged, or there is no valid QC
before it (none, one that ran more than 24 hours before the results, or one
from before the GC's calibration was last saved), the pop-up says so in red
and you must tick "I've checked these results although the QC failed /
wasn't judged". A result being processed again (or not final) can't be
approved until its new result is in. Approved results go out at once (a
backfill result also needs its release, as before). If an approved result
gets a new revision while vetting is on (a reprocess, a conflict Replace),
it waits for approval again: its values changed. Approval never changes a
result or a QC verdict.

**Rolling back while results wait: don't.** v8.4.0 has no vetting gate:
after a rollback every new result goes out unchecked, and the held ones go
out on a reprocess, a Write fresh or a QBench upload. **Approve (or keep the
hub on v9) while anything is held.** The Vetting page's count must read "No
results wait for approval." before you press Roll back; until it does, Roll
back lists the waiting results as busy work.

### LabVision picker

The sequence builder's **From LabVision** reads
`https://labvision.asaplabs.net/api/samples` (read-only). To point it
elsewhere, set `labvision_url` with the admin password, like `lem_url`.

## After setup

- Everyday releases: [`RELEASING.md`](RELEASING.md).
- Logs: `C:\ASAPApps\gc\data\app.log` for the app, `C:\ASAPApps\updater\updater.log`
  for staging, health checks, switches and rollbacks.
- Back up `C:\ASAPApps\gc\data\`. The hub makes its own nightly copy of
  `gc.db` and `settings.json` in `data\backups\`, but on the same disk; the
  store, the CDFs under `data\cdf\` and the results files are the only copy
  of that state on this server.
