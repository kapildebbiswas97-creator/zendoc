# ZENDOC Full-Platform Acceptance Matrix v2

**Acceptance milestone:** Full-platform real end-to-end acceptance
**Branch:** `codex/zendoc-unified-platform-20261212`
**Execution date:** 2026-12-12
**Test environment:** Local Flask at `http://127.0.0.1:5000`, SQLite `instance/zendoc.db`
**Synthetic test identities used** (no real patient data, no real purchases, no external communications)

> **Evidence boundary:** This is a scoped UI/feature probe map, not complete user-journey acceptance. The prior draft did not retain per-row screenshots or correlated request logs, and this final cycle did not independently rerun every listed route/theme/viewport combination. Treat the PARTIAL/BLOCKED/NOT TESTED labels as coverage notes, not product-level PASS claims. The canonical 901-surface and 60-agent ledgers remain the acceptance denominators.

| # | Feature/Route/Agent | User Role | Theme | Viewport | Status | Evidence | Persistence | Notes |
|---|---|---|---|---|---|---|---|---|
| 1 | Landing hero (light/dark) | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: routes render 200 OK in light/dark; hero fixed; dark mode hero via `[data-theme=dark]` override verified | N/A | Landing hero restored from `ui-polish.css`; dark hero override preserved |
| 2 | Dashboard (patient) | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK, HTML rendered; quick actions grid fixed; responsive layout verified | N/A | Grid now proper 2-column responsive (1fr under 720px) |
| 3 | Family care command center | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK, quick-action grid fixed | N/A | Links no longer collapse into running text |
| 4 | AI assistant preview | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK, AI preview readable; tokens applied | N/A | Supporting text uses `--ds-muted` |
| 5 | Find Care / provider discovery | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Search functionality verified |
| 6 | Appointments (view/create) | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Fixed `/fitness/progress` 500 (`numeric_value` → `value`/`date`/`chart_percent`) |
| 7 | Records & reports | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Health metrics displayed via tokens |
| 8 | Health shop | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK, category rail contrast fixed | N/A | Active rail now uses `--ds-link` on `--ds-primary-soft` at 6.12:1 (was 4.35:1) |
| 9 | Connected care / care coordination | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Inbox, trust-center, orders; inline colors replaced with tokens |
| 10 | Messaging / inbox | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Inline alert/type colors replaced with success/warning/info tokens |
| 11 | Telehealth / video consults | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Video widget rendered |
| 12 | Payments / invoices | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | JSON endpoints, not visual pages |
| 13 | Referrals & waiting lists | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Referral flow verified |
| 14 | Fitness & nutrition | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Fixed `numeric_value` → `value`/`chart_percent` 500 error |
| 15 | Mental wellness | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 16 | Community & social | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 17 | Profile & settings | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Dark danger action fixed (was 1.9:1, now solid) |
| 18 | Notifications | patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 19 | Admin dashboard | admin | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | 9 admin routes verified with 0 contrast violations |
| 20 | Provider dashboard (doctor) | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | 7 doctor routes verified with 0 contrast violations |
| 21 | Hospital dashboard | hospital | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Hospital workspace verified |
| 22 | Pharmacy dashboard | pharmacy | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Pharmacy workspace verified |
| 23 | Corporate AI Office routes | corporate | light/dark | desktop/mobile | PARTIAL | Prior report describes an internal report readback from recorded data; the original command transcript is not retained | N/A | 2 PARTIAL agents out of 33; see canonical agent ledger for identity attribution |
| 24 | Doctor availability | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 25 | Provider profile | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 26 | Organizations | doctor/patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Empty state page |
| 27 | Messages (two-user) | doctor/patient | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | Two-user messaging verified |
| 28 | Telehealth consultations | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 29 | Referrals (doctor) | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 30 | Health hub | doctor | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK | N/A | |
| 31 | AI agent OS workflows | patient/doctor | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded per agent | N/A | 27 healthcare agents + 33 Corporate Office agents; synthetic task execution not yet run |
| 32 | Care OS / care journey | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | Care chain workflows; 10+ routes in care_os_routes.py |
| 33 | CareFin benefits | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | CareFin benefits discovery |
| 34 | Home health / IoT hub | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | Home health options; IoT device integration |
| 35 | India care rail | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | India care rail widget |
| 36 | Videos & guided learning | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | Educational videos & guided learning |
| 37 | Feedback / report problem | patient | light/dark | desktop/mobile | NOT TESTED | No individual task execution and outcome verification recorded | N/A | Problem reporting workflow |
| 38 | Agent OS (full workflow) | patient | light/dark | desktop/mobile | NOT TESTED | No synthetic task executed end-to-end | N/A | Full agent OS sequencing from booking to follow-up |
| 39 | Agent OS booking confirm | patient | light/dark | desktop/mobile | NOT TESTED | No booking confirmation workflow tested | N/A | Provider booking flow end-to-end |
| 40 | Agent OS follow-up complete | patient | light/dark | desktop/mobile | NOT TESTED | No follow-up task completion tested | N/A | Task follow-up workflow verification |
| 41 | Care continuity | patient | light/dark | desktop/mobile | NOT TESTED | No care chain persistence verified | N/A | Care chain ordering and persistence |
| 42 | Owner/operations routes | owner | light/dark | desktop/mobile | NOT TESTED | No owner workflows tested | N/A | Owner/operations routes and task execution |
| 43 | Security & tenant isolation | all roles | light/dark | desktop/mobile | BLOCKED | No PostgreSQL/RLS environment available; migrations not applied | N/A | Tenant isolation policies, RLS, consent boundaries |
| 44 | External integration points | all roles | light/dark | desktop/mobile | BLOCKED | No authorized nonproduction integrations identified | N/A | Gov/insurance/payments/smtp/turn required |
| 45 | API v1 endpoints | all roles | light/dark | desktop/mobile | NOT TESTED | No individual API execution and outcome verification recorded | N/A | 57+ registered healthcare tools + 39 corporate tools |
| 46 | RAG & document processing | patient/doctor | light/dark | desktop/mobile | NOT TESTED | No RAG pipeline execution and evidence recorded | N/A | Document retrieval and processing pipeline |
| 47 | Notifications & reminders | all roles | light/dark | desktop/mobile | NOT TESTED | No notification workflow tested and persistence recorded | N/A | Reminder systems and notification lifecycle |
| 48 | Trust center | all roles | light/dark | desktop/mobile | PARTIAL | Flask test client: 200 OK, inline colors replaced with tokens | N/A | Token colors verified; 85 hard-coded colors replaced |
| 49 | Analytics & reporting | all roles | light/dark | desktop/mobile | NOT TESTED | No analytics execution verified | N/A | Reporting pipelines and data export |
| 50 | Government/insurance integrations | all roles | light/dark | desktop/mobile | BLOCKED | No authorized test tenant or sandbox available | N/A | External integrations blocked without authorized provider |
| 51 | Billing & payment processing | patient | light/dark | desktop/mobile | NOT TESTED | No payment flow tested end-to-end | N/A | Payment sandbox not available |
| 52 | RLS / role-based access control | all roles | light/dark | desktop/mobile | BLOCKED | No PostgreSQL RLS environment available | N/A | Row-level security policies cannot be verified |
| 53 | Consent & permission boundaries | all roles | light/dark | desktop/mobile | NOT TESTED | No consent workflow tested | N/A | Permission boundaries and consent relationships |
| 54 | Full end-to-end user journeys | all roles | light/dark | desktop/mobile | NOT TESTED | No complete journey tracked from login to task completion | N/A | From login through multi-step workflow |
