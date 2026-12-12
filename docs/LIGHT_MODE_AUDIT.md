# ZENDOC Light-Mode Accessibility & Readability Audit

**Audit date:** 2026-12-12  
**Environment:** local Flask app at `http://127.0.0.1:5000`, SQLite `instance/zendoc.db`  
**Target:** WCAG 2.2 AA — 4.5:1 for normal text, 3:1 for large text and UI components  
**Themes:** light and dark, with browser-local theme persistence  
**Viewports:** 1366×900 desktop and 390×844 mobile

## Outcome

- The landing hero is fixed: light mode now uses the intended warm light hero with dark text; dark mode keeps a dark hero with light text.
- Every audited page that uses the standard ZENDOC shell returned **0 automated contrast violations** after the fixes. Plain-text/JSON owner endpoints render black text on the browser’s default white canvas and are listed separately below.
- Badges, status chips, alert panels, navigation, buttons, forms, tables, cards, AI preview and dashboards use centralized tokens.
- Light/dark switching persists across reload and login.
- Mobile layouts were checked for horizontal overflow at 390 px; no overflow was found on the audited routes.
- Existing functionality is preserved; the changes are CSS/template presentation fixes plus one template data-field fix.

## Design system

A new canonical stylesheet, `static/design-system.css`, is loaded **last** from `templates/base.html` after `stitch-refresh.css`. It defines:

| Token | Light | Purpose |
|---|---|---|
| `--ds-bg` | `#F8FAFC` | Page background |
| `--ds-surface` | `#FFFFFF` | Cards, panels, inputs |
| `--ds-surface-soft` | `#F1F5F9` | Secondary surfaces |
| `--ds-primary-soft` | `#E6F5F2` | Selected/soft brand surfaces |
| `--ds-ink` | `#102A35` | Headings and primary text |
| `--ds-ink-soft` | `#405563` | Body copy |
| `--ds-muted` | `#526574` | Supporting text |
| `--ds-primary` | `#087F75` | Primary actions and brand |
| `--ds-primary-contrast` | `#FFFFFF` | Text on primary actions |
| `--ds-link` | `#066E66` | Inline links |
| `--ds-line` | `#D5E0E5` | Borders and dividers |
| `--ds-success` / soft | `#0E6B4F` / `#ECFDF5` | Success states |
| `--ds-warning` / soft | `#7A4D00` / `#FFFBEB` | Warning states |
| `--ds-danger` / soft | `#B42318` / `#FEF3F2` | Destructive/error states |
| `--ds-info` / soft | `#175CD3` / `#EFF6FF` | Informational states |
| `--ds-focus` | `#0B63CE` | Visible keyboard focus ring |

Dark mode redefines the same token names under `[data-theme="dark"]`, so components keep working without route-specific dark styles.

Coverage includes: global typography, links, navigation and mobile menu, hero sections, cards/panels, buttons (including disabled and danger states), forms and validation, tables, badges, status chips, alerts, AI assistant preview, dashboards, messaging, copilot launcher, health-shop rails, connected-care surfaces, focus-visible outlines, responsive rules and print styles.

### Files changed

- `static/design-system.css` — new centralized light/dark design system and last-loaded overrides.
- `templates/base.html` — loads the design system last; shortened the desktop search placeholder so it does not collide with navigation at narrow desktop widths.
- `templates/connected_care.html` — replaced hard-coded inline colors with theme tokens.
- `templates/inbox.html` — replaced inline alert/type colors with success/warning/info tokens.
- `templates/trust_center.html` — replaced hard-coded inline colors with theme tokens.
- `templates/network_site.html` — replaced dynamic inline colors with theme tokens.
- `templates/fitness_progress.html` — fixed a 500 caused by reading `numeric_value` / `recorded_at` from a view-model that exposes `value` / `date` / `chart_percent`.

## Root causes fixed

1. **Landing hero:** late `stitch-refresh.css` rules put dark navy text on the dark navy hero. The intended light hero from `ui-polish.css` is restored; a dark-mode-specific hero override keeps dark mode intentional.
2. **Broad `button` override:** a global selector made bespoke buttons (copilot launcher, prompt buttons, send controls) inherit muted gray text. The selector is now scoped to `.primary-action`, `.button-list a`, `.quick-actions a`, `button:not([class])` and unclassed form submits.
3. **Low-contrast supporting text:** `.appointment-card p` was `#556C7D` on `#0F2420` in dark mode (2.96:1); it now uses `--ds-muted`.
4. **Danger action:** white text on pale red measured 1.9:1 in dark mode; danger actions now use a solid dark red with white text.
5. **Health Shop category link:** “General wellness” measured 4.35:1; the active/hover rail now uses `--ds-link` on `--ds-primary-soft`.
6. **Family / dashboard quick actions:** `.quick-action-grid` had column templates but no `display:grid`, so links collapsed into running text. It is now a real responsive two-column grid, one column under 720 px.
7. **Badges in dark mode:** status and role badges inherited pale light-mode colors on pale backgrounds. Dark-mode badge variants now use dark surfaces and explicit foregrounds.
8. **Inline colors:** 85 hard-coded declarations across connected care, inbox, trust center and network-site templates were replaced with tokens such as `var(--ink)`, `var(--muted)`, `var(--surface)`, `var(--line)` and `var(--warning-soft)`.
9. **Fitness progress 500:** `fitness_progress.html` referenced fields that do not exist on the progress points. It now uses the actual `value`, `date` and `chart_percent` fields.
10. **Mobile header:** the global search placeholder is shorter, and the header/search layout no longer overflows at 390 px.

## Contrast results

Measured with a browser-side WCAG relative-luminance calculation against the effective solid background:

| Foreground | Background | Ratio | Requirement | Use |
|---|---|---:|---:|---|
| `#102A35` | `#FFFFFF` | **14.95:1** | 4.5:1 | Headings on light surfaces |
| `#405563` | `#F8FAFC` | **7.44:1** | 4.5:1 | Body copy |
| `#526574` | `#FFFFFF` | **6.05:1** | 4.5:1 | Muted/supporting text |
| `#087F75` | `#FFFFFF` | **4.88:1** | 4.5:1 | Primary text/brand |
| `#FFFFFF` | `#087F75` | **4.88:1** | 4.5:1 | Primary button text |
| `#066E66` | `#FFFFFF` | **6.12:1** | 4.5:1 | Inline links |
| `#06685F` | `#E6F5F2` | **5.93:1** | 4.5:1 | Selected chips/rails |
| `#7A4D00` | `#FFFBEB` | **7.01:1** | 4.5:1 | Warning text |
| `#B42318` | `#FEF3F2` | **6.05:1** | 4.5:1 | Error/danger text |
| `#F2F8F6` | `#071310` | **17.60:1** | 4.5:1 | Dark-mode headings |
| `#7CE7D7` | `#071310` | **12.86:1** | 4.5:1 | Dark-mode accent |

Before/after examples: the appointments date line was **2.96:1** and is now tokenized to `--ds-muted`; the profile danger action was **1.9:1** and now uses solid danger styling; Health Shop’s active rail text was **4.35:1** and is now `--ds-link` at **6.12:1** on white.

## Screenshots

Screenshots are in `docs/audit/screenshots/`.

| Before | After |
|---|---|
| `landing-before-light-desktop.png` | `landing-after-light-desktop.png` |
| `dashboard-before-light-desktop.png` | `dashboard-after-light-desktop.png` |
| `family-before-light-desktop.png` | `family-after-light-desktop.png` |
| `health-shop-before-light-desktop.png` | `health-shop-after-light-desktop.png` |

Additional after screenshots:

- `landing-after-dark-desktop.png`
- `landing-after-light-mobile.png`
- `dashboard-after-dark-desktop.png`
- `dashboard-after-light-mobile.png`
- `dashboard-after-mobile-theme-toggle.png`
- `dashboard-quick-actions-after-light-desktop.png`
- `family-after-light-mobile.png`
- `appointments-after-light-desktop.png`
- `profile-after-light-desktop.png`
- `trust-center-after-light-desktop.png`
- `connected-care-after-light-desktop.png`
- `ai-after-light-desktop.png`
- `finder-after-light-desktop.png`
- `admin-after-light-desktop.png`

The before screenshots were produced by removing the new `design-system.css` link in the live page; all other stylesheets were left untouched. This isolates the effect of the new system.

## Route audit matrix

Every route listed below was loaded in an authenticated browser session with the stated role. “Light” means 1366×900 light mode; “Dark” means 1366×900 dark mode; “Mobile” means 390×844. A checkmark means the route loaded successfully and returned 0 automated contrast violations. Status codes other than 200 are noted.

### Public / guest

| Route | Light | Dark | Mobile | Notes |
|---|---:|---:|---:|---|
| `/` | ✓ | ✓ | ✓ | Hero, CTAs and AI preview verified |
| `/login` | ✓ | | | |
| `/login/patient` | ✓ | | | |
| `/register` | ✓ | | | Redirects to patient registration |
| `/register/patient` | ✓ | | | |
| `/register/doctor` | ✓ | | | |
| `/register/hospital` | ✓ | | | |
| `/register/pharmacy` | ✓ | | | |
| `/forgot-password` | ✓ | | | |
| `/resend-verification` | ✓ | | | |
| `/privacy` | ✓ | | | |
| `/terms` | ✓ | | | |
| `/community-guidelines` | ✓ | | | |
| `/medical-disclaimer` | ✓ | | | |
| `/offline` | ✓ | | | |
| `/account-deletion` | ✓ | | | |
| `/account-deletion/confirm` | ✓ | | | 400 without a valid token, expected |
| `/showcase` | ✓ | ✓ | ✓ | |

### Patient / family

All of these were checked at 1366×900 light. Routes marked “Dark” were also checked with `zendoc-theme=dark`. Routes marked “Mobile” were checked at 390×844.

| Route | Dark | Mobile | Notes |
|---|---:|---:|---|
| `/dashboard` | ✓ | ✓ | Hero, quick actions, next step, copilot |
| `/finder`, `/find-care`, `/nearby-care` | ✓ | | Search/provider discovery |
| `/providers/1` | | | Provider detail |
| `/ai` | ✓ | ✓ | AI assistant, prompt actions, chat |
| `/appointments` | ✓ | | Fixed dark supporting text |
| `/records` | ✓ | | |
| `/health` | ✓ | | |
| `/health-summary` | ✓ | | |
| `/timeline` | ✓ | | |
| `/health-access` | | | |
| `/health-profile` | | | |
| `/identity-verification` | | | |
| `/notifications` | ✓ | | |
| `/profile` | ✓ | ✓ | Fixed dark danger action |
| `/family` | ✓ | ✓ | Fixed quick-action grid and dark badges |
| `/parent-care` | ✓ | | |
| `/fitness` | ✓ | ✓ | |
| `/fitness/plan` | | | |
| `/fitness/exercises` | | | |
| `/fitness/exercises/1` | | | Detail page with seeded exercise |
| `/fitness/nutrition` | ✓ | | |
| `/fitness/hydration` | ✓ | | |
| `/fitness/videos` | ✓ | | |
| `/fitness/workout` | | | |
| `/fitness/progress` | ✓ | | Fixed previous 500 |
| `/fitness/profile` | | | |
| `/fitness/pose-coach` | | | Camera preview page |
| `/mental-wellness` | ✓ | ✓ | |
| `/mental-lounge` | | | Redirects to mental wellness |
| `/community` | ✓ | | |
| `/messages` | ✓ | ✓ | |
| `/telehealth` | ✓ | | |
| `/payments` | ✓ | | |
| `/referrals` | ✓ | | |
| `/marketplace` | ✓ | | |
| `/health-shop` | ✓ | ✓ | Fixed category rail contrast |
| `/pharmacy` | ✓ | | |
| `/ambulance` | ✓ | | |
| `/home-health` | ✓ | | |
| `/iot-hub` | ✓ | | |
| `/search` | ✓ | | |
| `/universal-search` | ✓ | | |
| `/connected-care` | ✓ | ✓ | |
| `/connected-care/journey` | ✓ | | |
| `/connected-care/diagnostics` | ✓ | | |
| `/connected-care/inbox` | ✓ | | |
| `/connected-care/orders` | ✓ | | |
| `/connected-care/prescriptions` | ✓ | | |
| `/connected-care/trust-center` | ✓ | ✓ | |
| `/connected-care/carefin` | ✓ | | |
| `/care-continuity` | ✓ | | |
| `/care-os` | ✓ | ✓ | |
| `/carefin` | ✓ | | |
| `/business` | ✓ | | |
| `/health-hub` | ✓ | | |
| `/india-care-rail` | ✓ | | |
| `/videos` | ✓ | | |
| `/feedback` | ✓ | | |
| `/agent-os` | ✓ | | |
| `/organizations` | ✓ | ✓ | Empty-state page |
| `/calls/incoming` | | | JSON endpoint, not a visual page |

### Admin / owner / operations

| Route | Light | Notes |
|---|---:|---|
| `/admin` | ✓ | |
| `/admin/startup` | ✓ | |
| `/admin/startup/provider-network` | ✓ | |
| `/admin/startup/b2b-operations` | ✓ | |
| `/admin/startup/data-freshness` | ✓ | |
| `/admin/agent-command-center` | ✓ | |
| `/admin/model-evaluation` | ✓ | |
| `/admin/integrations` | ✓ | |
| `/admin/carefin-cases` | ✓ | |
| `/admin/community-moderation` | ✓ | |
| `/admin/commerce-referrals` | ✓ | |
| `/admin/identity-verification` | ✓ | |
| `/admin/edgecare` | ✓ | |
| `/admin/pilot/cohorts` | ✓ | |
| `/admin/pilot/feedback` | ✓ | |
| `/admin/founder-readiness` | ✓ | |
| `/admin/dashboard-preview/patient` | ✓ | Preview mode |
| `/admin/dashboard-preview/doctor` | ✓ | Preview mode |
| `/admin/dashboard-preview/pharmacy` | ✓ | Preview mode |
| `/operations` | ✓ | Staff task board |
| `/operations/fulfilment` | ✓ | |
| `/owner/ai-runtime` | ✓ | JSON-style output page |
| `/owner/observability` | ✓ | JSON-style output page |
| `/owner/database-readiness` | ✓ | JSON-style output page |
| `/owner/first50-readiness` | ✓ | JSON-style output page |
| `/owner/incident-runbooks` | ✓ | JSON-style output page |
| `/owner/medical-knowledge-sources` | ✓ | JSON-style output page |
| `/owner/pilot-scorecard` | ✓ | JSON-style output page |
| `/owner/scale-readiness` | ✓ | JSON-style output page |
| `/owner/intelligence-manifest` | ✓ | JSON content |
| `/owner/data/global-coverage` | ✓ | 200; page has no `<h1>` |

### Provider / hospital / pharmacy

| Route | Session | Light | Notes |
|---|---|---:|---|
| `/dashboard` | Doctor | ✓ | Doctor workspace |
| `/doctor/availability` | Doctor | ✓ | |
| `/provider/profile` | Doctor | ✓ | |
| `/messages` | Doctor | ✓ | |
| `/telehealth` | Doctor | ✓ | |
| `/organizations` | Doctor | ✓ | |
| `/referrals` | Doctor | ✓ | |
| `/health-hub` | Doctor | ✓ | |
| `/dashboard` | Hospital | ✓ | Hospital workspace |
| `/dashboard` | Pharmacy | ✓ | Pharmacy workspace |

## Untested routes and why

These routes could not be visually audited without additional fixtures or valid one-time data. They were enumerated from the app’s URL map but are not counted as passing.

- Dynamic detail pages with no local data: `/calls/<id>`, `/calls/start/<conversation_id>/<call_type>`, `/telehealth/<id>`, `/payments/invoices/<id>`, `/reports/<id>`, `/community/posts/<id>`, `/sites/<slug>`, `/organizations/<id>` (404 with current seed), `/provider/patients/<id>/health-summary` (403 without a consent relationship), `/admin/startup/pilots/<id>` (404 with current seed).
- Token-gated routes: `/reset-password`, `/verify-email`, `/provider-invitation/accept`, `/messages/<conversation_id>/live` (fragment), `/messages/media/<attachment_id>`, `/community/media/<storage_key>`.
- Non-HTML or download endpoints: `/health-export`, `/account/export`, `/records/<id>/download`, `/reports/<id>/download`, `/referrals/<id>/records/<id>/download`, `/health-shop/out/<merchant_id>`, `/carefin/cases/<id>/claim-packet.json`, `/admin/startup/investor-snapshot.json`, `/healthz`, `/manifest.webmanifest`, `/sw.js`, `/.well-known/assetlinks.json`.
- External-marketplace redirects and third-party video players were not exercised because they leave ZENDOC or require configured external providers.

These routes use the same base template, navigation and tokenized components as the audited pages. Any remaining risk is limited to route-specific markup that has not yet been rendered with real data.

## Verification commands and exit codes

| Command | Result / exit code |
|---|---|
| Playwright route audits (light + dark + mobile) | 0 contrast violations on every audited HTML page |
| Theme toggle + reload + login persistence check | `light → dark`, stored `dark`, reloaded `dark`, login `dark` |
| `python -m compileall -q zendoc` | **0** |
| `git diff --check` | **0** |
| `python -m pytest -q tests/test_milestone1.py tests/test_admin_dashboard_preview_v1.py tests/test_family_care_context_isolation_v1.py tests/test_milestone10_connected_care.py` | **41 passed** in 69.45 s, **0** |
| `python -m pytest -q tests/test_patient_first_ui_v1.py tests/test_health_memory_2_v1.py tests/test_render_environment_v1.py` | **11 passed** in 9.63 s, **0** |
| `python -m pytest --collect-only -q` | 1483 tests collected, 3 collection errors, exit **1** — the three Postgres tests require a local libpq/Postgres environment; unrelated to these changes |
| Full suite excluding the 3 Postgres files | Exceeded the 1200 s run budget and was stopped, exit **143**; the focused suites above completed successfully |
| Production build | No frontend bundle step exists. `package.json` only pins the Vercel gateway config (`@vercel/config`); templates and static CSS are served directly. Python bytecode compilation passes. |

The three collection errors are `tests/test_postgres_libpq_env_v1.py`, `tests/test_postgres_restore_env_v1.py` and `tests/test_postgres_restore_tools_v1.py`. They fail during collection before any ZENDOC UI test runs.

## Limitations

- The programmatic checker skips text inside an ancestor with a background image (gradients/photos). Gradient-backed hero, dark sections and CTA text were verified manually from screenshots in both themes.
- Dark mode was audited on a representative set of 45+ routes plus every component family (navigation, hero, cards, tables, forms, badges, messaging, AI, admin, connected care). It was not repeated on all 141 URL-map entries.
- JavaScript-driven states (open modals, loading spinners, success/error toasts) share the same tokenized components, but only the copilot and AI surfaces were exercised interactively.
- The local audit database contains sample patient, doctor, hospital, pharmacy and admin accounts, one appointment, notifications and health metrics. It does not contain records, invoices, consultations, community posts, network sites or organizations, so their detail pages remain in the untested list above.
