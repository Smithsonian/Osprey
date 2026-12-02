# Osprey Web App

Flask dashboard for the Smithsonian Digitization Program Office (DPO)
digitization workflows: project dashboards, folder/file tracking, QC
(visual and transcription), reports, and invoice reconciliation. A
separate worker API under `/api/` receives updates from the Osprey
worker processes.

## Layout

- `app.py` — Flask app, login, dashboard and QC routes
- `web/` — blueprints for files, projects, reports, invoices, sysadmin
- `api/` — worker/read API blueprint (`/api/...`)
- `osprey/` — DB pool (`osprey/db.py`) and service layer (`osprey/services/`)
- `templates/`, `static/` — Jinja2 templates and assets
- `static/vendor/` — self-hosted frontend libraries (Bootstrap, Font Awesome,
  DataTables, jQuery, Chart.js, JSZip); see "Frontend dependencies" below
- `scripts/` — nightly pregenerated-report jobs (see `scripts/README.md`)
- `db/` — SQL applied by hand for the report materialization and transcription profile tables
- `tests/` — pytest suite and the axe-based a11y checks (`tests/a11y/`)

## Frontend dependencies

Bootstrap, Font Awesome, DataTables (+ Buttons), jQuery, Chart.js and JSZip
are vendored into `static/vendor/` rather than loaded from a CDN, so the app
doesn't depend on a third-party host being reachable. Versions are pinned in
`PACKAGES` in `scripts/sync_vendor.py`, which downloads each package's npm
tarball from the registry (stdlib only, no Node needed) and copies the dist
files `templates/base.html` (and the chart pages) reference into
`static/vendor/`. `static/vendor/` is committed, so the script only runs when
bumping a version:

```bash
python3 scripts/sync_vendor.py
```

To bump a version, edit the pin in `PACKAGES`, run the above, and commit
the changed files under `static/vendor/`. The script also fetches
`tests/a11y/axe.min.js` for the accessibility tests.

## View conventions

Shared plumbing lives at the app level, so routes (in `app.py` and in the
`web/` blueprints) don't repeat it:

- **Template context** — `inject_site_context()` in `app.py` adds
  `site_env`, `site_net`, `site_ver` and `analytics_code` to every
  template. Don't pass them to `render_template()`; an explicit kwarg with
  the same name still overrides the injected value if a view needs to.
- **Error pages** — `render_error(error_msg, status_code, project_alias=None)`
  in `web/errors.py` renders `error.html` and returns `(body, status)`.
  With `project_alias`, the page's "Go back" link points to that
  project's dashboard; otherwise it points to the homepage.
- **API-only deployments** — when `site_net == "api"`,
  `redirect_web_routes_on_api_site()` (a `before_request` hook) sends every
  browser route to the API route list (`/api/`). The API blueprint, static
  files, the favicon and unmatched URLs (404) are not redirected. New
  routes get this automatically; no per-route check is needed.

## QC decision

A folder's QC Passed / QC Failed result is computed by
`folder_passes_qc()` in `osprey/services/qc.py`, called from
`qc_process()` (image folders) and `qc_process_transcript()`
(transcription folders) in `app.py`.

**Input:** the sample size (`qc_files` rows for the folder), the number of
sampled files rated Critical (1), Major (2) and Minor (3), and the
project's `qc_settings` row. Thresholds are in percent.

**Method:** `qc_settings.qc_method` (and `transcription_qc_settings.qc_method`)
picks the rule; sysadmins set it on *Sysadmin > QC Settings*. Rows without a
value use `weighted`. Apply `db/add_qc_method.sql` to add the columns.

*`weighted` (default):* critical issues are a hard gate; major and minor
are blended into one weighted rate.

| Check                  | Counted issues                         | Fails when % is over    |
|------------------------|----------------------------------------|-------------------------|
| Critical               | critical                               | `qc_threshold_critical` |
| Weighted major + minor | major × `w_major` + minor × `w_minor`  | `weighted_rate`         |

Example, 400-file sample with defaults (0 / 1 / 0.3 / 6): 10 major + 46
minor = 23.8 weighted = 5.95% → passes; 10 major + 47 minor = 6.025% → fails.

*`cumulative` (the original rule):* each issue also counts against the
thresholds of the less severe categories:

| Check    | Counted issues            | Fails when % is over      |
|----------|---------------------------|---------------------------|
| Critical | critical                  | `qc_threshold_critical`   |
| Major    | critical + major          | `qc_threshold_major`      |
| Minor    | critical + major + minor  | `qc_threshold_minor`      |

So `qc_threshold_minor` is effectively the cap on *all* issues combined.
Example with defaults (0 / 1.5 / 4): 6 major + 10 minor = 4.0% total →
passes; 6 major + 16 minor = 5.5% total → fails.

In both, equal to the threshold passes; only exceeding it fails.

**Output:** `True` (passed) / `False` (failed). Raises `ValueError` on an
empty sample or an unknown `qc_method`. Results saved before a rule or
method change are not recalculated.

**Recorded method:** saving a result stamps the method used on
`qc_folders.qc_method` / `transcription_qc_folders.qc_method`; a reset
clears it. `NULL` on a decided folder means it was saved before the column
existed, so results can be told apart if a project switches method.

**Saving (`qc_done()`, POST only):** the result shown on `qc_done.html` is
display-only. On submit, `qc_done()`:

1. Rejects (403) anyone other than the folder's assigned reviewer
   (`qc_folders.qc_by`, set when `qc_process()` claims the folder).
2. Reloads the sample with `load_folder_qc_counts()` and rejects (400) if
   it is empty or any sampled file is still unrated (`file_qc` 9/NULL).
3. Recomputes pass/fail with `folder_passes_qc()` and saves that. The
   posted `qc_status` is ignored; a mismatch is logged as a warning.

Transcription *source* QC (`qc_transcription_done()`) is a separate flow
and still takes the posted value.

## Dashboard folder filters (transcription projects)

The folder list on the project dashboard (`static/js/dashboard_folders.js`,
`matchesFilter()`) is loaded from `GET /api/projects/<alias>`, which uses
`list_for_project()` in `osprey/services/folders.py`.

For transcription projects each folder row has `has_transcriptions`
(1/0): 1 when at least one file in the folder has a
`transcription_files_text` row, from any source. Image projects don't
send the field, so it is treated as 0.

| Filter                     | Folders shown                                                          |
|----------------------------|------------------------------------------------------------------------|
| Transcribed                | `has_transcriptions = 1` (shown even when project QC is off)           |
| Transcription QC Passed    | transcribed, available, has a "Transcription QC Passed" badge, no Failed badge |
| Transcription QC Failed    | transcribed, has any "Transcription QC Failed" badge                   |
| Transcription QC Pending   | transcribed, available, no transcription QC badge yet                  |

The three Transcription QC filters only appear when project QC is on.
Pass/fail per source comes from the `transcription_qc_status` badges
written by `qc_transcription_done()`.

## Transcription profile

A built-in report (`report_id = transcription_profile`, transcription
projects only) that profiles the transcribed text of each transcription
source in three tabs:

1. **Fill rate**: per field, the share of transcribed files that are
   *filled*, *NonString* or *empty*. NonString = the value is only marks
   (the `!!!` illegible marker, `--`, `?`, ...) or a listed `nonstring`
   term (`N/A`, `none`, ...). Partly illegible values (`Sm!!! County`)
   count as filled.
2. **Common values**: the most frequent values per field, with
   near-identical spellings grouped together.
3. **Suspicious values**: values that may be errors or hallucinations,
   scored by several signals, with a link to an example file.

The dashboard's File Checks tab also shows a compact fill-rate panel for
the selected folder, linking to the full report.

### Code structure

| File | Role |
|---|---|
| `osprey/services/transcription_profile_analysis.py` | Pure logic (no DB): normalization, fuzzy grouping, scoring |
| `osprey/services/transcription_profile.py` | DB side: settings, streaming rows, storing and reading results |
| `scripts/materialize_reports.py` | Runs the profile when the `transcription_profile` job is claimed |
| `scripts/queue_nightly_reports.py` | Queues one job per transcription project every night |
| `web/reports.py`, `templates/reports_transcription_profile.html` | Report page |
| `api/routes/folders.py` (`/api/folders/<id>/transcription_fill`), `static/js/dashboard_transcription_fill.js` | Dashboard panel |
| `db/transcription_profile.sql` | Tables (apply by hand) |
| `tests/test_transcription_profile.py` | Unit tests for the analysis helpers |

### Input

`transcription_sources` → `transcription_fields` → `transcription_files_text`
(one row per file and field), plus `transcription_files` for each file's
folder. A file counts toward a source's denominator when it has at least
one text row for that source, so folders that have not been transcribed
yet do not lower the fill rate.

### Output (tables in `db/transcription_profile.sql`)

- `transcription_profile_fill`: one row per source, folder and field with
  `total_files`, `filled` and `nonstring` (empty = the rest). The report
  sums it over folders; the dashboard panel reads one folder.
- `transcription_profile_results`: one JSON document per source:
  `{"fields": [{field_name, filled, distinct, free_text, common: [...]}], "suspicious": [...]}`.
- `report_materializations`: run status, duration, rows read (the
  existing table).

A source's rows are deleted and rewritten on each run, so a reader in
that window can briefly see an empty panel.

### How values are compared

Every value is **normalized** first: Unicode NFKC, casefolded, whitespace
collapsed and outer punctuation stripped (`"  Smith, J. "` → `"smith, j"`).
Terms are normalized the same way.

**Grouping** (per field):

1. The `canonical_pool` most frequent distinct values are grouped greedily,
   most frequent first, using rapidfuzz `fuzz.ratio` ≥ `fuzzy_threshold`.
2. Every other value is matched to its closest group head (in chunks with
   `process.cdist`); below the threshold it forms its own group.

This bounds the work to roughly *distinct values × pool size* comparisons.
For example, 300k rows with 120k distinct values takes about 5 s and
under 100 MB.

**Free-text fields** (distinct / filled > `free_text_ratio`, e.g. notes)
are not grouped, and the rarity signals are skipped for them: almost
every value is unique, so "rare" would flag everything.

### Suspicious-value signals

Each signal that fires adds its weight (`w_*` in settings) to the score.
Values with score ≥ `min_score` are kept, then the top `max_suspicious`
across all fields are stored.

| Signal | Fires when |
|---|---|
| `rare` | The value's group has ≤ `rare_max_count` values (not for free text) |
| `novel` | Added to `rare`, scaled by how unlike the closest other value it is (`1 - similarity/100`) |
| `shape` | The value's character shape (letters `a`, digits `9`, runs collapsed: `2024-05-01` → `9-9-9`) is under 1% of the field's values |
| `length` | Length is an outlier: modified z-score > 3.5 (median/MAD) |
| `repeat` | The same word appears 3+ times in a row |
| `boilerplate` | Contains a `boilerplate` term (e.g. "the image shows") |

`shape` and `length` need at least 50 filled values in the field. These
constants are at the top of `transcription_profile_analysis.py`.

### Settings (per project, in the DB)

`transcription_profile_settings` (one row) and `transcription_profile_terms`
(`nonstring` = whole-value match, `boilerplate` = substring match). Both
are seeded with defaults the first time a project is profiled; edit them
with SQL, e.g.:

```sql
UPDATE transcription_profile_settings SET fuzzy_threshold = 85 WHERE project_id = 12;
INSERT INTO transcription_profile_terms (project_id, term_type, term) VALUES (12, 'nonstring', 'sin datos');
```

Changes apply on the next run. `fuzz.ratio` drops quickly on short
strings: one swapped letter in a 5-letter word (`Smith`/`Smiht`) scores
80, so the default 90 leaves those apart.

### Running

Nightly with the other reports (`scripts/run_nightly_reports.sh`). The
report's **Recompute** button (logged-in users) only queues a job; it runs
on the next `materialize_reports.py` pass.

### Requirements

`rapidfuzz` (in `requirements.txt`, uses numpy from pandas), and the four
tables from `db/transcription_profile.sql`:

```bash
mysql -u <user> -p <db_name> < db/transcription_profile.sql
```

## System admin page

`/sysadmin/` (`web/sysadmin.py`) is a set of read-only pages, so routine
lookups don't need a MySQL session. A link appears on `/home/` for users
who can open it.

| Page | Shows | Source |
|---|---|---|
| Status | Ongoing projects with no updates within their limit (a red count also shows on the Status tab), app/package versions, DB round-trip, cache size, nightly report status, last ERROR/CRITICAL log lines | `osprey/services/system_status.py`, `osprey/services/project_staleness.py` |
| Schema & tables | whether each hand-applied `db/*.sql` is in place; nightly per-project stats (e.g. `files_exif` rows); size and estimated rows per table | `information_schema`, `sysadmin_stats` |
| Users | every user and their flags, and projects per user (`users.pass` is never read); **Set inactive** button with a confirmation modal | `users`, `qc_projects` |
| Projects | users and `projects_settings` per project; transcription profile settings and terms | `projects`, `qc_projects`, `projects_settings`, `transcription_profile_*` |
| API keys | keys masked to the last 4 characters, expiry, last use, calls in the past 24h, recent invalid attempts | `api_keys`, `api_keys_usage` |
| Kiosks | latest check-in per machine over the past 30 days, compared with `OSPREY_KIOSKS` | `kiosk` |
| Audit | `audit_log` events newest first, filtered by project, type, action, who, dates or text; click a folder/file for its history, or an event for its request details from `ospreyaudit.log` (current and rotated files on this server) | `audit_log` |
| Reports | each `data_reports` row as live or pregenerated, who can see it (everyone or sysadmins), with last materialization | `data_reports`, `report_materializations` |
| Generate Reports | sysadmin-only report queries by project: live ones run on click (preview + CSV); pregenerated ones are queued and downloaded as CSV/XLSX | `sysadmin_reports`, `report_materializations` |
| Data Entry | choose a project, then a data type, then add/remove its list of values (e.g. folder names a report treats differently) | `project_custom_types`, `project_custom_values` |

Lookups live in `osprey/services/sysadmin_data.py` and are SELECT-only.

These actions write (POST + CSRF token, gate re-checked, logged at WARNING
with the username in `ospreyapp.log`): Requeue, Clear cache, Queue on
Generate Reports, Save/Remove on Data Entry, and Set inactive on Users. Running or downloading a sysadmin report is logged the
same way.

- **Requeue** (Reports page, pregenerated reports not already queued or
  running): same path as the report page's Recompute button. The job runs
  on the next `materialize_reports.py` pass, not immediately.
- **Clear cache** (Status page): empties the shared `FileSystemCache`
  directory for every process. Dashboards are slower until it refills.

- **Project updates** (Status page): an Ongoing project is flagged when its
  `projects_stats.updated_at` is older than `project_stale_hours` (default
  72) — usually a sign `osprey_worker` stopped for it. Per project, add a
  `projects_settings` row `stale_alert_hours` with the hours, or `0` to turn
  it off (useful for projects with no deliveries for a while). Only
  sysadmins see it.

Notes:

- `api_keys_usage` has no index on `created_at`, so usage is computed over
  the newest 100,000 rows by primary key (`API_USAGE_WINDOW`) instead of by
  date. Admin keys are never logged there.
- Per-project stats come from `sysadmin_stats` (apply
  `db/sysadmin_stats.sql` first). Jobs are defined in
  `osprey/services/sysadmin_stats.py` (`STAT_JOBS`: one SQL query returning
  `project_id` plus one column per stat). `queue_nightly_reports.py` queues
  each one as a built-in report (`project_id` 0, `report_id` `stat:<job>`),
  and `materialize_reports.py` runs it, so its status and errors appear on
  the Status page. Adding a stat needs no schema change. The pages never
  run these queries live, because they scan very large tables such as
  `files_exif`, which has one row per EXIF tag.
- **Generate Reports** reads `sysadmin_reports` (apply
  `db/sysadmin_reports.sql`; add rows by hand). These reports never show
  on project dashboards. `query` must be one read-only `SELECT`/`WITH`
  statement: `osprey/services/sysadmin_reports.py` refuses anything else
  (DML, `INTO OUTFILE`, `FOR UPDATE`, `SLEEP`, more than one statement)
  before it reaches MySQL. Live (`pregenerated = 0`) reports run in the
  request, so keep them fast. Pregenerated ones run as built-in jobs
  (`project_id` 0, `report_id` `sysrep:<id>`) every night and when
  queued. Their CSV/XLSX files go to `sysadmin_reports_folder` (default
  `sysadmin_reports/` in the app root, never `static/`), mode 0640, and
  only the newest run is kept. The cron user writes that folder and the
  web server reads it, so both need a shared group. On RHEL the folder
  also needs an SELinux label httpd can read (see deploy notes).
- **Sysadmin-only project reports** — a `data_reports` row with
  `sysadmin_only = 1` (apply `db/data_reports_sysadmin_only.sql`; set the
  flag by hand) stays a normal project report, with its chip on the
  dashboard and its page under `/reports/<alias>/<report_id>/`, but only
  sysadmins see either. Everyone else gets a 404, and the API leaves it
  out. A pregenerated one writes its CSV/XLSX to `sysadmin_reports_folder`
  instead of `static/reports/` and serves them from
  `/reports/<alias>/<report_id>/file/<csv|xlsx>`. Files move on the next
  run: after changing the flag on a pregenerated report, click **Requeue**
  on the Reports tab, because the last public run's files stay in
  `static/reports/` until that run finishes. Use this for a report that
  belongs with a project; use `sysadmin_reports` for one that should not
  appear on a dashboard at all.
- **Set inactive** sets `users.user_active = 0`. `/login` already refuses
  inactive users, and an open session stops authenticating on the user's
  next request. Project assignments and QC history are kept. You cannot
  deactivate your own account, so at least one active sysadmin always
  remains. **Reactivate** (shown in place of Set inactive for inactive
  users) sets `users.user_active = 1` back. The app's DB user needs
  `UPDATE` on `users.user_active`.
- **Data Entry** stores per-project lists of values by data type (apply
  `db/project_custom_data.sql`; add types to `project_custom_types` by
  hand). Each type belongs to one project (key `project_id` + `type_id`;
  types are not shared), and only projects with types appear in step 1. Values are text, number or date. Several can be added at once,
  one per line, and numbers and dates are normalised so duplicates match.
  Remove is a soft delete (`removed_by`/`removed_at`), and adding a removed
  value again restores it. Queries should read the `project_custom_data`
  view, which shows current values only, e.g.
  `... AND f.project_folder NOT IN (SELECT value FROM project_custom_data
  WHERE project_id = 12 AND type_id = 'special_folders')`.
- Table sizes come from `information_schema`: row counts are InnoDB
  estimates, and MySQL 8 may cache them for up to 24h.

- **Who** — users with `users.is_admin = 1`, and only when
  `site_net == "internal"`. Anyone else is redirected to `/home/`.
  `is_admin` also governs project management (create/edit projects, project
  links, invoice reconciliation) — one flag for both.
- **Schema** — apply `db/drop_sysadmin.sql` *before* deploying: `/home/`
  reads `is_admin` on internal sites. Grant with
  `UPDATE users SET is_admin = 1 WHERE username = '<username>';`.
- Each block fails independently (shown as "Unavailable: ..."), so a
  page still loads when the DB, a table or a log file is the problem.
- Log lines shown come from the last 256 KB of each file; they may contain
  query text, which is why the page is sysadmin-only.

## Setup

Requires Python 3.9+ and MySQL. The full database schema lives outside
this directory (`osprey_database_structure.sql` in the parent project).

```bash
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt
cp settings.py.template settings.py
```

Configuration is read from `settings.py`, which takes every value from
environment variables (see the template for the full list: `DB_HOST`,
`DB_USER`, `DB_PASSWORD`, `SECRET_KEY`, `LDAP_SERVER`, ...).
`settings.py` is gitignored — never commit credentials.

To serve the app under a sub-path (e.g. `https://host/osprey/`), set
`APP_ROOT=/osprey`. It is applied as the WSGI script root, so links,
redirects, static files and the session cookie all carry the prefix; the
reverse proxy can forward the path with or without the prefix. Build URLs
with `url_for` (or `request.script_root` where that is not possible), never
with a hardcoded leading `/`.

## Run (development)

```bash
OSPREY_ENV=dev venv/bin/python app.py
```

This starts the Werkzeug dev server. Production runs behind a real WSGI
server; `settings.py`'s `OSPREY_ENV=prod` switches on response
minification. Logging is verbose only when `OSPREY_ENV=dev`; any other
value logs WARNING and above.

## Logging

`logger.py` writes three files in `OSPREY_LOG_FOLDER` (default `logs/`):
`ospreyapp.log` (app, scripts), `ospreyapi.log` (`api/` blueprint) and
`ospreyaudit.log` (audit details, always at INFO; see *Audit log* below).
Names are fixed, so all gunicorn workers and the nightly scripts append to
the same files. The app does **not** rotate them: without a logrotate
rule they grow forever. Example `/etc/logrotate.d/osprey` (adjust paths
and user):

```
/path/to/web_app/logs/ospreyapp.log /path/to/web_app/logs/ospreyapi.log /path/to/web_app/logs/ospreyaudit.log {
    daily
    maxsize 100M
    rotate 14
    compress
    missingok
    notifempty
    su appuser appgroup
}
```

`maxsize` is only checked when logrotate runs (daily by default on RHEL).
On RHEL with SELinux, a non-standard log folder may need the `var_log_t`
label or logrotate will be denied (check `ausearch -m avc -ts recent`).

### Audit log

Every insert, update or delete on a project, folder or file (the `files`
and `transcription_files` tables, not the check/md5/exif tables) writes one
row to the `audit_log` table: who (web user, API key owner, or script),
when, the project/folder/file with name snapshots, and a short event name
such as `created`, `status_error`, `qc_decision`, `sent_to_dams` or
`deleted`. The request details go to `ospreyaudit.log` on a line with the
same `audit_id` and `request_id`. Rows are kept forever.

Create the table once: `mysql -u <user> -p <db_name> < db/audit_log.sql`.
Browse it on the sysadmin **Audit** tab (`/sysadmin/audit/`).
Until it exists, audited changes still succeed and each event is logged at
ERROR in `ospreyaudit.log` instead. To audit a new write, call
`osprey.audit.record(...)` right after it (see the module docstring).

```sql
-- history of one folder
SELECT event_at, actor, action, entity, event, file_name, note, request_id
FROM audit_log WHERE folder_ref = '9876' ORDER BY audit_id;
```

### Sysadmin report files (RHEL)

Pregenerated sysadmin reports are written by the cron user and served by
httpd from `sysadmin_reports_folder` (default `<app root>/sysadmin_reports`).
Create it once with a group both users share, and setgid so new files keep
that group (files are written 0640):

```bash
install -d -m 2750 -o <cron_user> -g <httpd_group> /path/to/web_app/sysadmin_reports
```

httpd only needs to read it. Under `/var/www` the default
`httpd_sys_content_t` label already allows that; elsewhere:

```bash
semanage fcontext -a -t httpd_sys_content_t "/path/to/web_app/sysadmin_reports(/.*)?"
restorecon -Rv /path/to/web_app/sysadmin_reports
```

If a download shows "Could not read the … file", check `ospreyapp.log` and
`ausearch -m avc -ts recent`: an `avc: denied { read }` entry means the
label is wrong; otherwise it is the group or file mode.

## Tests

```bash
venv/bin/python -m pytest tests/
```

The suite stubs the database and does not need MySQL. The accessibility
checks in `tests/a11y/test_a11y.py` (render templates statically, then run
axe in headless Chromium) are skipped unless Playwright and `axe.min.js` are
present. One-time setup:

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/playwright install chromium
python3 scripts/sync_vendor.py
```

## Nightly reports

Pregenerated report exports are queued and materialized out-of-band:

```bash
./scripts/run_nightly_reports.sh
```

This also profiles every transcription project (see "Transcription
profile"). Cron example in `scripts/cron/nightly_reports.cron.example`;
details in `scripts/README.md`.

## Security notes

- All configuration secrets (DB, LDAP, ArchivesSpace, `SECRET_KEY`)
  must come from environment variables. If a credential has ever been
  stored in a synced or shared copy of `settings.py`, rotate it.
- `static/reports/` and `static/image_previews/` hold generated data
  and are gitignored.
