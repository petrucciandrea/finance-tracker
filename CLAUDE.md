# Finance Tracker

Personal finance tracker, built in phases:

1. **Phase 1 (done)** — expense tracker: accounts, categories, transactions, multi-currency, CSV import
2. **Phase 2 (archived)** — budgeting: spending limits per category, current + historical status.
   The UI is archived — no nav link and no `/budgets` route — but `BudgetsPage`, its hooks/API
   client, the backend router and the data are all untouched. Re-enable by restoring the route.
3. **Phase 3 (done)** — portfolio tracker: stocks/ETFs/crypto, price sync jobs, net-worth view
4. **Phase 4 (done)** — planning engine: necessity taxonomy, 50/25/15/10 allocation model,
   survival budget, cut simulator, waterfall savings ladder with executable giroconti
5. **Physical assets** — vehicles (depreciation + manual valuations, plus deadlines:
   insurance, road tax, inspection, service) and precious metals (fractional positions:
   grams × purity × spot), counted in net worth on the "Beni" page
6. **Work profile** — `users.work_type` (employee / P.IVA forfettaria / ordinaria) in the
   profile's "Lavoro" section. Only `flat_rate` unlocks a section so far ("Fatture"):
   invoices issued → collected, taxes and INPS on a cash basis, the bollo per quarter, F24
   deadlines and payments (paid or scheduled), the suggested provision rate, and the
   accounts/holdings the provision sits in
7. **Credits and returns** — spend fronted for other people (a dinner on your card, friends pay you back
   in cash): `transactions.lent_amount` on the expense, `repayment_links` from the income that
   pays it back to each credit it closes (one bank movement may settle several), with
   `repayment_excess` or a written-off shortfall when it isn't exact, and `awaiting_credit` on
   money handed over before the spend exists (an advance);
   returns on your own purchases are positive expenses with `refunds_transaction_id`
8. **Alerts** — a banner on every page (`GET /alerts`): accounts that can't cover, or barely
   cover, what's scheduled to leave them; F24 lines and vehicle deadlines due within two weeks
9. **Four pillars** — the plan reads as operating cash → emergency fund → planned expenses
   (goals with a date, tax provision, vehicle deadlines) → long-term investing
   (`GET /planning/pillars`); medium-term goals can carry a `target_date`, holdings can fund goals
10. **Portfolio composition and guardrails** — allocation by asset class / region / sector /
   currency (pillar 4 only), per-product weights (user > reference file > type default), and
   user-set rules (targets, caps, idle cash, minimum invested share) with alerts
11. **Reports** — on-demand documents (`/reports`): movements (a statement with one account),
   month/year summary against the plan, net worth on a date, the P.IVA year. Each is a
   printable page ("Stampa / PDF" = the browser's print) and a CSV; nothing is stored

Single-user-per-account app; multi-user capable but built for personal use.

## Stack

- **Backend**: FastAPI + SQLAlchemy 2.0 + PostgreSQL 16, Alembic migrations, Poetry
- **Frontend**: React 19 + TypeScript + Vite + Tailwind CSS v4, TanStack Query, React Router, React Hook Form + Zod
- **Infra**: Docker Compose (`db`, `db_test`, `backend`, `frontend`)
- **Tests**: pytest + httpx TestClient against a dedicated Postgres test DB

## Layout

```
finance-tracker/
├── docker-compose.yml
├── Makefile                  # all common commands live here
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── .env                  # gitignored; .env.example is the template
│   ├── alembic/
│   │   ├── env.py            # reads DB URL from app settings, not alembic.ini
│   │   └── versions/
│   ├── app/
│   │   ├── main.py           # app factory, CORS, exception handlers, router mounting
│   │   ├── deps.py           # get_db, get_current_user
│   │   ├── core/
│   │   │   ├── config.py     # Pydantic Settings
│   │   │   └── security.py   # password hashing, JWT create/decode
│   │   ├── db/session.py     # engine + SessionLocal
│   │   ├── models/           # SQLAlchemy models (__init__.py + asset_transaction.py,
│   │   │                     # physical_asset.py, flat_rate.py, refresh_token.py)
│   │   ├── schemas/          # Pydantic schemas (all in __init__.py)
│   │   ├── routers/          # auth, accounts, categories, transactions, budgets,
│   │   │                     # planning, savings_goals, portfolio, physical_assets,
│   │   │                     # flat_rate, vehicle_deadlines, alerts,
│   │   │                     # portfolio_allocation, portfolio_rules, reports
│   │   ├── data/             # asset_exposures.json (reference weights of common ETFs)
│   │   └── services/         # exchange_rates, csv_import, asset_prices, net_worth,
│   │                         # necessity, planning, waterfall, transfers, periods,
│   │                         # ownership, physical_assets, flat_rate, credits, alerts,
│   │                         # pillars, portfolio_allocation, asset_profiles,
│   │                         # portfolio_rules, plan_alerts, transaction_filters,
│   │                         # net_worth_timeline, flat_rate_views,
│   │                         # reports/ (one module per report + csv_export)
│   └── tests/
└── frontend/
    └── src/
        ├── api/              # one module per resource + client.ts (axios + JWT)
        ├── types/index.ts    # mirrors backend Pydantic schemas
        ├── hooks/            # TanStack Query wrappers per resource
        ├── context/          # AuthContext
        ├── components/layout/
        └── pages/
```

## Commands

Always run from the repo root:

```bash
make up            # start all services
make down          # stop all services
make logs          # tail backend logs
make test          # migrate test DB, then run pytest
make test-reset-db # wipe + recreate the test DB (use when it gets inconsistent)
make migrate       # alembic upgrade head (dev DB)
make lint          # ruff + mypy
make lint-frontend # eslint + tsc
make check         # everything CI checks: both lints, the tests, the frontend build
make hooks         # once per clone: lint + lint-frontend before every git push
make shell-db      # psql into the dev DB
```

Never run `pytest` directly — `make test` applies migrations to `db_test` first, which the bare command skips.

Run `make check` before pushing code: CI runs the same steps and stops at the first lint
error, before the tests. Tests passing doesn't mean lint does (a test file over 100 columns
once turned a PR red). The pre-push hook covers the lint half; skip it once with
`git push --no-verify`.

## Design decisions (and why)

Things that look odd but are deliberate. Don't "fix" them without reading this.

### Money is Decimal/Numeric, never float
`Numeric` in models, `Decimal` in schemas, string in the JSON API. Float rounding errors are unacceptable in a finance app.

### Multi-currency: exchange rates are frozen at write time
Each transaction stores `amount`, `currency`, plus `amount_base_currency` and `exchange_rate` computed **at creation and never recomputed**. Recomputing on read would make last year's reports change every day. Live rates are only used for phase-3 portfolio valuation.

`update_transaction` recomputes the conversion **only** when `amount` or `date` change — editing a description must not touch the frozen rate.

### Soft delete everywhere
`accounts`, `categories`, `transactions`, `budgets` set `deleted_at` instead of deleting rows. Every query must filter `deleted_at IS NULL`. Transactions keep their FK to a deleted account/category on purpose — the frontend renders "deleted" rather than breaking history.

Categories are the exception to the "just soft-delete it" rule: deleting one that still has active subcategories returns 409, since a truncated hierarchy is worse to render than one orphaned FK.

**The one exception:** deleting a *user* (`DELETE /auth/me`, GDPR art. 17) hard-deletes
everything they own, soft-deleted rows included — a person asking to be forgotten gets
forgotten. `services/user_data.py` holds the ordered table registry (children first; the
FKs have no ON DELETE CASCADE) that drives both the erasure and `GET /auth/me/export`.
`test_user_data.py` fails when a table is neither in that registry nor in `GLOBAL_TABLES`, so
add every new table to one of the two. The export leaves out `password_hash` and
`refresh_tokens`; a wrong password on the delete is a 403, not 401 (the client would treat a
401 as an expired session and retry).

### Closed accounts are not deleted accounts
`accounts.closed_at` (a `DATE`, set/cleared by PATCH) marks an account as closed. Unlike
`deleted_at` it keeps the account in lists, balances and net worth. It only refuses
movements dated **after** the close (409, via `ownership.ensure_account_open_on`, also
called by `create_linked_transfer` / `create_cash_leg`; CSV previews flag such rows
unparsable). Back-dated fixes still go through.

Closing is refused before the last movement's date, in the future, or while the account
funds a goal. A non-zero balance is **not** refused — it stays in the totals rather than
silently vanishing; the UI warns instead.

### Every expense/income transaction has a category
If no `category_id` is supplied, the backend assigns (creating on first use) a **"Varie"** category of the matching type. Applies to manual creation, CSV import, and PATCH that clears the category. `type: transfer` is exempt — a transfer between your own accounts isn't a categorizable spend. A repayment (an income with `repayment_links`, see Credits) falls back to **"Rimborsi"** instead of "Varie", and an F24's movement to **"Tasse"** (see P.IVA).

### Refresh tokens are stored and rotated
`refresh_tokens` holds a SHA-256 hash of each issued refresh token. `/auth/refresh` revokes the used token and issues a new pair, so a stolen refresh token is single-use. This is what makes `/auth/logout` a real revocation rather than a client-side forget.

JWTs include a `jti` (random UUID) because `iat`/`exp` are second-resolution — without it, two tokens issued in the same second are byte-identical and collide on the `token_hash` unique index.

### Registration is gated by admin approval (switchable to open)
`REGISTRATION_MODE=approval` (the default, so a forgotten setting is not an open door)
creates the user with `users.approval_status = 'pending'` and emails `ADMIN_EMAIL` a link
to `/approvazione#token=…`. `open` approves immediately: that is the switch for opening
the app up, no code change. The migration leaves every existing user `approved`.

- The link only opens a page; approving/rejecting is a POST (`/auth/approvals/decision`).
  A GET that decides would be triggered by mail scanners prefetching the URL. The token is
  in the URL *fragment* so it never reaches a server log or Referer header.
- A decision is final (409 afterwards), so a link opened twice can't flip it.
- Login returns 403 `ACCOUNT_PENDING_APPROVAL` / `ACCOUNT_REJECTED` **only after the password
  matched**; before that it is still the one 401. `get_current_user` and `/auth/refresh`
  re-check the status too: a token outlives a rejection otherwise.
- Email is plain SMTP (`services/email.py`), run as a background task: a dead mail server
  must not turn a registration into a 500. Without `SMTP_HOST` the message is only logged
  (that is the dev workflow). Production refuses to boot in approval mode without
  `ADMIN_EMAIL`, `SMTP_HOST` and `SMTP_FROM`.
- Tests run with `registration_mode = "open"` (autouse fixture in `conftest.py`);
  `test_registration_approval.py` switches it back.

### Registration can be closed; accounts then come from a command
`REGISTRATION_MODE=closed` makes `POST /auth/register` answer 403 `REGISTRATION_CLOSED`. A
public deploy starts like that, with no SMTP settings at all, and accounts are made with
`make create-user EMAIL=…` (`app/create_user.py`: password asked interactively, never as an
argument; the account is created approved and email-confirmed). `GET /auth/config` tells the
frontend what is on (`registration_mode`, `email_enabled` = SMTP configured) so the login page
hides "Crea account" and "Password dimenticata?" instead of offering dead ends. Without SMTP
`send_email` logs only "not sent" in production: the body holds links that are credentials.

### Moving a personal account to production: `app/transfer_user.py`
`TARGET_DATABASE_URL=… python -m app.transfer_user EMAIL [--dry-run]` copies **one** user and
all they own from the app's own database into another (the target URL comes from the
environment, never argv). It walks `OWNED_TABLES` in reverse (parents first), copies the
shared `assets` rows the user's holdings point at, and leaves out refresh tokens. Rows that
point at rows of their own table (subcategories, the two legs of a transfer) go in with
those links empty and get them back at the end, since any insertion order can hit a
cycle. The target must be at the same Alembic revision; the copy is one transaction and an
existing user is refused, not overwritten. Cached prices and rates are not copied.
`test_transfer_user.py` runs it against a throw-away database on the test server.

### Demo user: `make seed-demo`, real prices, never invented ones
`app/seed_demo.py` (re)creates `demo@example.com` (password in the script, overridable with
`DEMO_PASSWORD`) with history from **1 January 2025** (fixed, not relative to today) over several
current accounts, savings, cash and three investment accounts (EUR ETFs/stock, USD stocks, USD
crypto), plus physical assets (car, motorcycle, gold coins and jewellery, silver bars; metal costs
derive from the real spot) with past vehicle deadlines done and paid. The story: an employee until
May 2025 (salary, then final pay and TFR), on a P.IVA forfettaria from June 2025
(`work_type = flat_rate`): monthly invoices that grow from ~900 € to ~5,500 €, each collected the
month after on its client's usual days (random 2–6 week delays bunched two months into one and left
the next empty), so the 2026 advances (computed on a small 2025) fall far short of 2026's taxes; a
"Conto Tasse" provision source gets the suggested share of each collection and pays every F24
already due. The first year is lean: the ETF plan and transfers to savings pause and the savings
account tops up the current one. The ETF plan is the "PAC ETF" goal (VWCE.DE, 285 € on the 5th,
bought in fractions; the lean months are a product pause), beside the residual long-term goal.
The monthly giroconti to the emergency fund, the car and the PAC are counted toward their goals
(`savings_allocations`), as one made by hand would be. A few dinners/holidays are fronted for friends (credits), the latest only partly repaid; one
repayment is rounded up (excess), one falls short with the rest written off, one
transfer settles two credits at once, and an advance is paid before its spend (another still
waits for its dinner). Two online orders
are partly returned (resi).
Crypto is bought only within the last ~355 days: CoinGecko's free tier refuses older history. It
refuses `ENVIRONMENT=production`. Prices and FX come from the real providers through the normal
cache services, because `asset_prices` / `exchange_rates` / `assets` are **shared by every user**:
made-up quotes would corrupt the owner's real valuations. So it needs network, and any failed
fetch aborts before the commit. Spending is seeded (`random.Random(2026)`) and the run is
rejected, writing nothing, if any account would be overdrawn. `--reset` erases the demo user with
`erase_user`; vehicle deadlines and the crypto window are relative to today.

### Retention: purge only what nothing points at
`python -m app.purge` (`make purge`, `make purge-dry` to preview) applies
`services/retention.py`; the app never runs it by itself, so the deployment must schedule it
(on Render a cron job — paid-only, so a commented sketch in `render.yaml`; until then run
`make purge` by hand). It removes old refresh tokens (7 days after expiry/revocation), soft-deleted rows older
than 30 days, rejected accounts after 30 days and never-confirmed ones after 14 (windows are
`*_RETENTION_DAYS` settings).

A soft-deleted row is purged **only if no other row references it**. A deleted account or
category that live transactions still point at stays, because those transactions keep the FK so
history renders "deleted" (see Soft delete above). It walks `OWNED_TABLES` children-first, so
freeing a parent happens in the same run; rows of the same table that point at each other (the
two legs of a transfer) are purged together because a single `DELETE` is checked at the end.
The privacy text states these windows: keep both in step.

### Dependencies are locked and audited
`backend/poetry.lock` is committed and the Dockerfile copies it without a wildcard: a build
must not resolve "whatever is newest today". After changing dependencies, rebuild the image
(`docker compose up -d --build backend`) rather than trusting what was installed by hand in a
running container. Check for known vulnerabilities with `pip-audit` (install it ad hoc in the
container) and `npm audit` in `frontend/`; both were clean at the last upgrade, except `pip`
itself, which the Dockerfile now upgrades.

JWTs use PyJWT. `python-jose` was dropped: no fix exists for its open advisory and it drags
in the unmaintained `ecdsa`. Ruff's `UP042` (`(str, Enum)` → `StrEnum`) is ignored on
purpose — see `pyproject.toml`. The TestClient prints a one-off warning about moving from
`httpx` to `httpx2`; it only concerns the tests.

### Production refuses to boot on unsafe settings
`Settings.validate_production_setup` rejects, when `ENVIRONMENT=production`: `DEBUG=true`
(Starlette would return full tracebacks past our error handler, and SQLAlchemy echoes
every statement with its parameters), a JWT secret under 32 characters or the
`.env.example` placeholder, CORS `*`, and approval mode without admin email + SMTP. `/docs`,
`/redoc` and `/openapi.json` are off in production.

Deployment (steps in `DEPLOY.md`): Neon for Postgres (direct connection string), Render
for the API (`render.yaml`, free tier), Vercel for the frontend (`frontend/vercel.json`
proxies `/api/v1` to Render, so no CORS), GitHub for CI and the `Deploy` workflow. That
workflow runs after CI is green on `main`: `alembic upgrade head` against Neon **first**,
then Render's deploy hook for that commit, so migrations must stay compatible with the
code still running (add now, drop in a later release). Render's own auto-deploy is off.
Vercel, on the other hand, publishes the frontend as soon as the push lands, minutes before
the API: a new response field must be read tolerantly (missing = empty, as `repaysOf` does),
or the page crashes in that window.
Free Render web services block outbound SMTP on ports 25/465/587 (use a mail provider
with another port, e.g. 2525) and have no cron jobs, so the purge job is commented out
in `render.yaml`. The Vercel rewrite adds a proxy hop, so `TRUSTED_PROXY_COUNT` must be
verified through the Vercel domain (below). Vercel's free tier is non-commercial and
all API traffic transits it: keep the privacy text's processor list accurate.
The backend has to be one
long-lived process (rate limiter and CSV preview are in memory), so no serverless and
`numInstances: 1`. `Dockerfile` is the dev image (dev tools, `--reload` via compose);
`Dockerfile.prod` is the one deployed: main dependencies only, non-root, no `.env`
(`backend/.dockerignore`). `DATABASE_URL` is rewritten to the psycopg driver in `Settings`
because hosts hand out `postgres://`. The static frontend sends a strict CSP, which is why
the theme bootstrap is `public/theme-init.js` and not an inline script.

### Auth endpoints are rate limited, in memory, per client IP
`core/rate_limit.py` (a dependency on register, login, refresh, password change and the
approval endpoints) answers 429 with `Retry-After`. It is process-local like the CSV
preview store: one worker only, otherwise each worker counts separately — move both to
Redis together. The counters are global, so `conftest.py` resets them before each test.

**Client IP behind a proxy:** `client_ip()` trusts only the last `TRUSTED_PROXY_COUNT`
entries of `X-Forwarded-For`, counted from the right (default 0: ignore the header). Do not
use uvicorn's `--forwarded-allow-ips='*'` instead — everything left of what our own
proxies appended is chosen by the caller, so trusting it lets anyone get a fresh bucket per
request (we measured: 12 spoofed attempts, no 429). On Render the right value is **1**: it
appends the address of its own edge (a few values, not the visitor's), so the limit is shared
among visitors but a forged header buys nothing — verified with 25 spoofed attempts
(19 passed, i.e. two buckets of 10). Through Vercel's rewrite the real client address never
reaches the app. Fine for one user; before opening registration call the API directly (CORS)
or limit per account (`DEPLOY.md` has the re-check).

### Sessions: single-use refresh, password change revokes the rest
Rotation claims a refresh token with a conditional `UPDATE … WHERE revoked_at IS NULL`, so
two concurrent refreshes can't both win. Presenting an already-revoked token is just a 401:
it deliberately does **not** revoke the user's other sessions, because several tabs share
one `localStorage` token and an ordinary rotation race would log them all out.
`POST /auth/me/password` revokes every refresh token and returns a fresh `TokenPair`
(not 204) for the current device, which the frontend stores — otherwise the person who
changed the password would be the one logged out at the next refresh.

Emails are lowercased at the schema (`LowerEmail`); the unique index is case-sensitive.
Login verifies against `DUMMY_PASSWORD_HASH` for unknown emails so response time doesn't
reveal whether the account exists.

### CSV import: bad rows are flagged, bad files are 422
`csv_import.py` caps the upload (2 MB, 5000 rows) and turns a non-UTF-8 or malformed file
into `CsvImportError` → 422 envelope. Per-row problems (NaN/Infinity/≥1e10 amounts, unknown
or malformed currency, a ticker outside `SYMBOL_PATTERN`) make the row unparsable in the
preview instead of a 500 at confirm that would drop the batch. The symbol check matters
because the ticker is interpolated into an outbound Yahoo URL. The handlers are plain `def`
(threadpool): the parser does a DB query per row and must not block the event loop.

### Email verification and password reset use stateless signed links
`email_verified_at` is stamped on every user that existed when the column was added; new
accounts must confirm before logging in (`REQUIRE_EMAIL_VERIFICATION`, off in tests via an
autouse fixture). Login answers 403 `EMAIL_NOT_VERIFIED` after the password matched, as with
approval. Both flows email a JWT in the URL fragment; there is no token table.

- A reset token carries a fingerprint of the current `password_hash` (`pwd` claim), so it
  works exactly once: after the password changes the claim no longer matches. Confirming a
  reset revokes every session and also marks the address verified (they read the mailbox).
- **One email per user, not two.** With approval on, registration mails only the admin; on
  approval the user gets a single message that is both "approved" and the confirmation link.
  With approval off, registration sends the confirmation link. For that reason login checks
  approval *before* verification (a pending user has no confirmation email to look for), and
  resend does nothing until the account is approved.
- Request/resend endpoints answer a uniform 202 and send in the background, so neither the
  body nor the response time shows whether an address has an account.
- **Not done:** changing the email from the profile (`PATCH /auth/me`) is still immediate and
  unverified. A proper flow needs a confirmation sent to the *new* address first.

### Consent and legal pages
Registration needs `accept_terms: true` (`Literal[True]` in the schema, so calling the API
directly can't skip it) and stores `terms_accepted_at` + `terms_version`. Users that predate
it stay NULL on purpose: they were never asked, and backfilling would fake a consent.
`TERMS_VERSION` (backend setting) and `LEGAL.version` (`frontend/src/lib/legal.ts`) must be
bumped together when the privacy policy or terms change materially.

`/privacy` and `/termini` are public routes. The controller's identity comes from build-time
env vars, not the repo: `VITE_LEGAL_CONTROLLER`, `VITE_LEGAL_EMAIL` (a public contact,
**not** `ADMIN_EMAIL`), optional `VITE_LEGAL_ADDRESS` and `VITE_LEGAL_HOSTING`. While the first
two are unset the pages show a warning banner. The privacy text points to the profile's
"Dati e privacy" section for self-service export/deletion: keep it true if those change.

### Login leaks nothing about which emails exist
Unknown email and wrong password both return the same 401 with the same message. Don't "improve" the error message.

### Query-parameter models need `Annotated[..., Query()]`
```python
params: Annotated[TransactionListParams, Query()]   # correct
params: TransactionListParams = Depends()            # generates a request body on a GET
```
Also: don't use `default_factory` on list fields in these models — FastAPI passes the factory object through instead of resolving it. Use `| None = None` and apply the default inside the handler.

### Read aggregate query results via `row._mapping`
`getattr(row, "category_id", None)` silently returns `None` when the label collides with a real column name elsewhere in the join. `row._mapping["category_id"]` is unambiguous.

### Budget periods are calendar-based
`monthly` = calendar month, `yearly` = calendar year, regardless of `start_date`. `start_date` only bounds the start: a budget created mid-month doesn't count spend from before it existed. `GET /budgets/status?date=YYYY-MM-DD` serves both current and historical periods — there is no separate history endpoint.

Budgets can only be set on **expense** categories (422 otherwise).

### Necessity taxonomy: nullable, inherited, never backfilled
`categories.necessity_level` (primary/useful/discretionary, **expense only**) and
`transactions.necessity_level_override` (**expense only**). Effective level is
`COALESCE(override, category.necessity_level, parent.necessity_level)` — both joins
LEFT, since `category_id` is nullable.

Existing rows start NULL and are reported as an explicit `unclassified` bucket with a
coverage percentage. Backfilling them to `primary` would produce a survival budget and
an emergency-fund target that look plausible and are wrong.

`categories.excluded_from_income_base` (**income only**) keeps refunds and reversals out
of the allocation model's denominator — CSV import types rows by sign alone, so they all
arrive as `income`.

### The allocation plan is mutable, but a past month keeps its percentages
`allocation_plans` is get-or-created with the 50/25/15/10 preset on first read, and has
**no unique index on `user_id`** on purpose: that would turn two concurrent first reads
into a 500, whereas the "Varie" get-or-create stays soft because a duplicate row is
harmless. The oldest surviving row wins.

The row is the plan *now*. Editing the percentages changes the current month and the ones
after it, never the months before: `planning.record_percentages` (called by PATCH only when
a percentage actually changed — the form resends all four) upserts an
`allocation_plan_versions` row valid from today's month (unique per user and month, a second
edit in the month replaces it). The first edit also writes the values until then from
`HISTORY_START` (1900-01-01). Nothing was backfilled: a user with no version reads the live
row everywhere, which is what they saw before. Readers take the version in force
(`percentages_on`); a range spanning a change (`allocation_between` over a year) adds up each
part's targets (`plan_segments`) and reports their share of the income as the bucket's
percentage. Versions are per user, not per plan row, and have no soft delete. Lookback,
operating-cash months and the source account stay unversioned: they only steer what is
computed today. It used to rewrite every past month, so one edit changed a year of
plan-vs-actual. The four percentages move together (the DB constrains them to sum to 100).

### An unknown average is `None`, never `0`
`average_monthly_primary_expenses` returns `None` when there isn't one complete month of
history. Zero would claim the user needs nothing to live on — and would mark a dynamic
emergency-fund target as already met, releasing the whole savings quota to the next rung.
Averages ignore the month in progress and count only whole months.

### Waterfall: pillar order, then priority, 95% band, downward roll-up
The savings quota fills the goals **pillar by pillar** (tax provision first, as a debt; then
emergency fund → planned expenses → investing, `waterfall.PILLAR_RANK` from `kind`) and,
inside a pillar, in `priority` order, spilling into the next only when the one above is
full. `priority` never crosses a pillar: a long-term goal numbered 0 still comes after the
emergency fund. A drained emergency fund refills itself for free — its gap reopens and
it is top priority again. A rung counts as funded at **95%**: without the band a dynamic
target starves the ladder forever with micro top-ups.

No unique index on `(user_id, priority)` — Postgres checks per statement and the ORM
updates row by row, so swapping two priorities always collides. Order is
`(priority, created_at)`.

A **holding** funds at most one goal; an account's **cash** may fund several, and
`waterfall.goal_values` splits its balance in cascade order (each goal up to its target; an
open-ended or not-yet-knowable target takes the rest). What is left once all of them are full
is that account's *excess*: a pool the cascade draws from after the operating one, with the
giroconto leaving that account. So a dedicated account above its goal's target also yields
excess — an overfunded rung still never "gives money back" to itself, but the extra moves on.
There is **at most one open-ended rung without a monthly contribution** (the "residual"), and
open-ended is only for a `long_term` goal (422 otherwise; rows stored before the rule stay):
filled pillar by pillar, an open-ended goal in pillar 2 or 3 would starve every pillar after it.
The other two rules are router-enforced 409s, since neither rule's scope fits a unique index on
its table.

**PAC (piano di accumulo).** `savings_goals.pac` (long-term only, CHECK + 422) makes a goal a PAC.
Its products are goal sources on a holding with `monthly_amount` + `purchase_day` (CHECK: both or
neither, holdings only). They may be added **before the first purchase**: by `symbol` +
`asset_type`, looked up like a portfolio buy, on an investment/crypto account. The goal's
`monthly_contribution` is the **sum of its products**: a model property, never stored, so it can't
drift. The cascade asks that much a month, less what its allocations already put in this month
(`allocated_by_goal`), capped at the gap with a fixed target. It **doesn't close the cascade**, open-ended
or not, so any number of PACs sit beside the one residual goal (placed above it). A PAC without products
asks nothing. Still pillar 4: it only gets what pillars 1–3 leave, and a short month shows as
`this_month_amount < monthly_contribution` in the row, never as a banner (early in the month the
salary may not be in yet). The pillar's `monthly_required` is the sum of the PACs. Turning `pac` off
keeps the products as plain sources without a plan.
A product counts in a month (`SavingsGoalSource.is_active_in`, summed by `contribution_in(year,
month)`, which is what the cascade asks) unless it is paused that month or was added after that
month's purchase day. The purchase day is always the working day the broker executes on
(`periods.next_business_day`, moved there from `flat_rate` so the model can use it). The row's statuses
use the same test, so a product shown as "next month" is never in this month's amount.
A product can be **paused** (a rebalance): `paused_since` + optional `resume_on` (excluded), dates
rather than a flag so past months read as they were and a pause can end by itself. A month is paused
when the pause starts by its end, even after the purchase day ("stop" means this month too), and
doesn't end by that day. Then the product is out of the month's amount, gets the `paused` status,
and has no alert and no commitment (bought anyway, it reads as done). A pause doesn't
redistribute its amount: the UI suggests raising another product to keep the total. A new pause
overwrites the old one. PATCH `resume_on` alone resumes; on the pause's first day it erases it. A PAC's
other sources (the cash account, holdings without a plan) are edited in its dialog, so "Fonti collegate"
isn't in a PAC's menu.

The giroconto is half of it; the purchase is the other half. `services/pac.py:month_status` reads
each product's buys in the month from `asset_transactions`, on read, like the alerts. So a PAC entered
mid-month, or a buy imported days later, reads right without a check run once. The day is clamped to
the month and moved to the next working day (`periods.next_business_day`, as brokers do). The
statuses are: done (≥ 90% of the amount: whole shares and fees never make it exact), partial,
scheduled, late (3 days past with nothing bought), next_month (added after this month's day, not
bought). A missed month is **not** carried over: a PAC is a habit, not a debt. Late → the
`pac_purchase_late` alert (once per month). Purchases due within 7 days and not made are
**commitments** of the broker account (base-currency accounts only), so `account_short`/`account_near`
warn before the day. They are passed to `alerts.commitments` from `build_alerts` only, not from
`operating_cash`: they never leave pillar 1. Pillar 4's goal form starts as a PAC without a target, and
the target is labelled as the total value to stop at. A monthly amount typed as the target made a
running PAC read as reached.

**Giroconti made by hand count too.** A `savings_allocations` row is what makes money "already
placed" for the quota and a contribution. `services/goal_allocations.py:record_allocation` writes
it for the execute endpoint, for `POST /transactions/transfers` with `goal_id` (same commit,
rolled back whole on a refusal), and for `POST /planning/goals/{id}/allocations` (a giroconto
recorded earlier; `GET …/transfers?date=` lists the month's counted ones and candidates, `DELETE
…/allocations/{id}` unlinks without touching the movement). Only the **incoming leg of a linked
pair** landing on one of the goal's accounts qualifies (the outgoing leg's id is accepted and
mapped): a pair's amount/date can't be edited, so the frozen amount stays true, and unpaired
transfers are opening balances and cash legs, not savings. The month is the leg's date.
Deleting an account that funds a goal is a 409 too — it would vanish from the balance map
and the goal would silently read as unfunded.

Sources are accounts only. An asset source would put a live price + FX call per position
behind a plain GET.

### A transfer MAY have a counterpart
`transactions.counterpart_transaction_id` pairs the two legs of a giroconto. Every opening
balance and portfolio cash leg still has NULL there, so nothing may assume a transfer is
paired. Deleting one leg retires both plus its `savings_allocations` row; editing one
leg's `amount`/`date` is a 409.

Linked pairs come from `services/transfers.py:create_linked_transfer`, called by the waterfall
execute endpoint and by `POST /transactions/transfers` (the manual giroconto form). A plain
`POST /transactions` with `type: transfer` still writes a single unpaired row.

A linked pair is listed as one row (`merge_transfer_legs` hides the incoming leg), so a
PATCH of `description` or `category_id` on either leg is mirrored onto the other. A
transfer's category is optional and must be `transfer`-type — never "Varie". A portfolio
buy/sell takes the same optional `category_id` for its cash leg (create only; later edits
go through the transaction itself).

Giroconti are **same-currency only** (422 otherwise): converting means calling `get_rate`
inside a multi-row write.

### Budgets roll up subcategories
A budget on a parent counts its children's spend — matching `category_id` exactly meant a
budget on "Casa" reported zero while everything sat under "Affitto". Roll-up is downward
only. One active budget per `(category, period)`, enforced by a partial unique index.

### Cache services never commit the caller's session
`get_rate` / `get_price` and their history variants `flush()` and leave the transaction to
the caller. They used to commit outright, so a cache miss halfway through a multi-row
write persisted a half-finished state. The cost: a read-only endpoint must commit if it
wants a fetched rate to stick — `/holdings`, `/net-worth` and `/history` do so explicitly.

**Resolve every rate before the first `db.add()`** in any handler that writes more than
one row.

### Physical assets: in net worth, never in cash
`physical_assets` holds vehicles and precious metals (CHECK constraints keep each kind's
columns apart). They add to `total_net_worth` and the history chart, but never to
`total_cash_balance` — a car or a gold bar doesn't extend the survival budget's runway or
fund a waterfall rung.
The history chart (`period=all`) starts at the first account or portfolio movement, not at
the oldest asset's purchase: a car bought years before tracking began would draw years of "net
worth = the car" and then a cliff when the opening balances land. Assets set the start only
when there are no movements at all.

- **Vehicles** are one object, bought and sold whole (`/sell`, `/unsell`; purchase and
  sale live on the row). They depreciate at `depreciation_rate` per year, compounded daily
  from an anchor: the purchase, or the latest `physical_asset_valuations` row on or before
  the date. A valuation re-anchors the curve, it doesn't freeze the value.
- **Metals** are a *position*, bought into and sold from by the gram: weight, prices and
  dates live in `physical_asset_movements` (buy/sell), and the row's purchase/sale columns
  are NULL by CHECK. Creating a metal records its first buy; prices are edited through the
  movements (a PATCH of `purchase_price` on a metal is 422), while a PATCH of
  `purchase_date` re-dates the first buy — ledger re-walked, rate reconverted, cash leg
  moved, closed-account rule applied. Cost is weighted-average, in
  base currency, as in `compute_holding_positions`; a buy with no price (a gift) makes the
  held grams' cost unknown (`None`) until the position is emptied. Every write re-walks the
  would-be ledger and refuses one that sells grams not held on that date — including
  deleting a buy that a later sale relied on. The only movement can't be deleted (delete
  the asset). An emptied position reads as sold (`sold_at` = last sale).
- Value = grams held × purity × spot. Jewellery too: workmanship has no dependable resale
  market, so melt value is the honest estimate. Spot comes from Yahoo
  `GC=F`/`SI=F`/`PL=F` (USD per troy ounce, ÷ 31.1034768 for grams) through seeded
  `assets` rows with `asset_type = 'metal'`, so the `asset_prices` cache and history
  backfill apply unchanged. `metal` is deliberately not in the API's `AssetType` enum.
- An unavailable quote makes `current_value_base_currency` `None`, never `0`, and
  the net-worth total skips it rather than 500ing.
- Paying for a purchase (or collecting a sale) from an account is optional and writes a
  one-sided `transfer` via `services/transfers.py:create_cash_leg` — the same helper the
  portfolio's buy/sell cash leg uses. Same-currency only (422 otherwise). Editing a
  vehicle's price/date moves its leg; deleting an asset or a movement retires its legs.

### Credits: the spend is netted when it is booked, the rest is an asset
An expense can carry `lent_amount` (same currency, `0 < lent_amount <= abs(amount)`, CHECK):
the share paid on behalf of others. Two things follow, both in `services/credits.py`:

- **The spend counts only the user's own share, immediately, in the month of the expense.**
  `net_expense_base()` is the SQL expression (same frozen rate, so no live rate is read) used
  by budgets, `spend_by_necessity*` and `/transactions/summary`; client side `ownShareBase`
  mirrors it. The alternative, netting when the money comes back, was rejected on purpose: it
  rewrites months already closed, or leaves a month with negative spend.
- **What hasn't come back is a credit**: `total_credits_value` in net worth and
  `total_credits_base_currency` in `/history`, valued at the expense's frozen rate. Never in
  `total_cash_balance`: like a car, it doesn't extend the survival budget's runway or fund a
  waterfall rung. Cash is untouched by all this: balances always sum the real movements, so
  the dinner takes 100 out of the card and net worth only 25.

The repayment is an `income` with one `repayment_links` row per credit it closes (expense +
amount), so a friend paying back three dinners with one transfer stays one row. With no category chosen it files
itself under **"Rimborsi"** (`ownership.get_or_create_refunds_category`: an existing income
category of that name is reused, a new one is created with `excluded_from_income_base`);
linking an existing income moves it there unless the same edit picks a category, and unlinking
moves it out of "Rimborsi" to "Varie", since that category is kept out of the income base. It
moves cash and closes the credit but is **not income**: `income_total`, `income_by_category` and
the summary count only its excess (see below), the invoice candidates filter
`~credits.is_repayment()`, and net worth and spend don't change when it arrives. This is a
different thing from the "Rimborsi" income category flagged `excluded_from_income_base`, which
stays for money back from third parties that nobody fronted. A returned purchase now has its own
model (see Returns).

Rules, all in `routers/transactions.py` / `services/credits.py`: a repayment is positive, in the
**same currency** as the expense (credit is valued at the expense's rate; a second conversion
would be needed otherwise), and what the repayments of an expense close can't exceed
`lent_amount` (422). **Any date**, earlier than the expense included (see Advances below); these hold per link (`validate_repayment_links`), and the links
add up to the amount minus the excess. An expense with live repayments can't be deleted, or have its
`lent_amount` cleared or lowered below what was repaid (409). An income
already collecting an invoice can't become a repayment, nor the reverse (409). A CSV-imported
income becomes a repayment through PATCH `repays` (`[]` turns it back). The API takes
`repays: [{expense_id, amount}]`, or `repays_transaction_id` (+ `repayment_excess`) as shorthand
for one credit; with a list the excess is derived and never sent. A PATCH of the amount alone
keeps a single credit's excess and a multi-credit split (the excess follows). Neither
`repaid_amount` on an expense nor `repays` on an income is a column: `attach_repaid` sets them per
response, so every response with a transaction must go through it. Links are soft-deleted with
their repayment (and when re-pointed) so retention purges them together.
`transactions.repays_transaction_id` is the pre-links column, mapped as
`legacy_repays_transaction_id`, read by nothing and cleared on every write of a row's links. It
stays only for the deploy window. **The migration that drops it must first link any repayment
that the old code wrote in that window.** A credit that won't be paid back is either written off from the repayment's month
(the shortfall below) or closed by lowering `lent_amount` down to what came back. The latter
changes the expense's month, explicitly.

**Inexact repayments.** Over the open credits: the row keeps the whole bank movement and
`repayment_excess` says how much of it is above the credits. That part is income, at the row's
own frozen rate (`credits.income_counted_base()` + `counts_as_income()` in every income
aggregate; the links' amounts in every sum against a credit). It lands in the repayment's
category, so under an excluded "Rimborsi" it shows in the summary but stays out of the plan's
base. The row is never split, so the bank's record stays one row. An excess is accepted only
when every credit closes **exactly**. Raising `lent_amount` while one exists is a 409,
and unlinking clears it. Under the open credit: `close_credit_shortfall` (on create or PATCH,
write-only) runs `credits.close_shortfall`. That writes what is still open off as the user's
own spend for each linked credit, in the repayment's month and on its account, through the
in-kind offset pair below (cash doesn't move). The category is `shortfall_category_id`, or else
each credit's own (the dinner's "Ristoranti", if still a live leaf), or "Varie".

**Advances** (the friend pays today for next week's dinner): an income with
`awaiting_credit` (CHECK: income, no excess, not a return; no links, app-enforced). It isn't
income (`counts_as_income()` leaves it out) and files under "Rimborsi". In net worth it is a
**debt**: `total_advances_value` / `total_advances_base_currency`, subtracted, so the cash it
sits in doesn't raise net worth. Linking it makes it an ordinary repayment dated before its
expense: from the expense (`settle_advances`, write-only on create/PATCH: oldest first, the one
the credit can't take whole keeps an excess, one finding the credit closed is a 422) or from the
advance itself (`repays`). Either way `set_links` clears the flag, so a row never holds both the
flag and links (the router clears it before the excess too: the CHECK runs at every flush).
`credits.CreditLedger.split_on` nets **per expense**: before the expense date a repayment is
money held for the friend (a debt), not a credit closed early, so history reads right too.
`GET /transactions/advances` lists those waiting.

**Listing by what a row is.** `GET /transactions?kind=` (`credits.kind_filter`): `income` (counts
as income: no repayment or advance, a repayment with an excess does), `lent`, `open_credit`,
`repayment`, `advance`, `refund`. The list's "Entrate" asks for `kind=income`, not
`type=income`, which would include money that isn't income. The "Crediti e rimborsi" filter is
exclusive with the type control. A banner points at waiting advances and at credits open for
more than 30 days.

**Settled in kind** (the friend pays the *next* dinner instead of handing cash back):
`POST /transactions/credit-offsets` → `credits.create_offset` writes, on one account and in one
commit, the user's own share as an `expense` plus a repayment of the same amount, linked by
`transactions.offset_transaction_id` (each leg points at the other). The legs cancel in cash
(same rate, same account), the spend lands in the month of the offset with the category/necessity
chosen (no category → "Varie"), and the credit closes; it is not income, as with any repayment.
It reuses `validate_repayment`, so the cap and same-currency rules are the same (any date), and a
closed account refuses it. Not `counterpart_transaction_id` on purpose: that pair is listed as
one row (the positive leg is hidden) and mirrors category/description onto the other leg, which
would put an expense category on an income. Deleting either leg retires both; amount/date edits
and re-pointing the repayment are 409 (description and category stay free and are not mirrored).
Known limits: the two rows show in the account but not on the bank statement (they net to zero),
one credit per offset, and if the user's share exceeds the open credit the amount is capped at
it (what the user owes the friend isn't modelled: record that as a normal expense when paid).

### Returns (resi): a positive expense, netted in the month the money comes back
Part of the user's **own** purchase comes back (a return to a shop). It is an `expense` with a
**positive** amount and `refunds_transaction_id` → the purchase (`services/refunds.py`). Every
spend aggregate sums signed values, so it lowers the spend of the month it arrives in, in its
category and necessity, without any query knowing about returns. Income aggregates filter
`type = 'income'`, so it never shows there. The month of the return, not the purchase's: netting
the original month would rewrite a closed one (the same choice as credits). A category can read
negative in a month. Defaults: the purchase's category (if still a live leaf, else "Varie"),
its necessity override, and "Reso: …" as description.

Rules (422): positive, same currency, not before the purchase, and returns capped at the own
share (`abs(amount) − lent_amount`). A return can't front for others (CHECK) or repay a credit (router
too). The purchase can't be deleted, shrunk below what was returned, or moved after a return
(409). The CSV import types the shop's refund as `income`: PATCH `refunds_transaction_id` turns
it into an `expense` (amount, rate and date untouched; category → the purchase's), and unlinking
turns it back into an income in "Varie". **This is the only edit that changes `type`.** A
repayment, an offset leg or an invoice collection can't become a return (409).
`refunded_amount` (not a column) is set by `attach_repaid` on every expense with a negative
amount. The client shows a positive expense as incoming money (`amountKind`). This is a
different thing from the "Rimborsi" income category kept out of the base, which remains for
money that comes back without a purchase to point at.

### P.IVA forfettaria: cash basis, frozen years, two different debts
Everything filters on `invoices.collected_on`, never the issue date: an invoice issued in
December and paid in January is taxed in January's year (and listed under both).

Revenue = fee + rivalsa INPS 4% + €2 bollo charged to the client (both are revenue; the
bollo since AdE 428/2022; due above €77.47 of fee + rivalsa). Base = revenue × coefficient;
INPS = base × rate; imposta = (base − INPS **paid** in the year) × rate. The deduction comes
from the recorded F24s, so a per-invoice figure can't apply it and stays gross (safe side).
Advances (metodo storico): 100% of the tax (none ≤ €51.65, one November payment < €257.52,
else 40/60) + 80% of INPS (40/40).

`flat_rate_years` freezes the parameters per year, like exchange rates on transactions: the
INPS rate changes yearly. A new year copies the previous one, except the two per-year
choices: `provision_rate` restarts on the suggestion and `substitute_tax_rate` on automatic.
A NULL `substitute_tax_rate` is **automatic**: 5% for the start year and the four after it,
15% after, from `flat_rate_settings.activity_start_date` (15% without one). A value is an
override for someone who doesn't meet the 5%'s other conditions. Never copy an explicit 5%
forward — past the fifth year it would be wrong. Unique on `(user, year)`
with `INSERT … ON CONFLICT DO NOTHING`, unlike `allocation_plans`: a duplicate year row
would change the year's numbers, not just be harmless.

Two debts, on purpose — don't merge them:
- `tax_liability`: accrued on collected income minus every payment. **This** is what net
  worth and `/history` subtract. Advances paid ahead of the income make it negative (a
  credit). Counting next year's advances as debt would understate net worth by ~20% of
  first-year income until next year's income absorbed them. It is also exposed split
  (`tax_position`: `total_tax_debt` / `total_tax_credit`, two rows in one KPI cell), so an
  advance paid doesn't vanish into a smaller debt. The year in progress stays gross (accrued
  = debt, its advances = credit) until it closes; closed years are settled per fiscal year,
  imposta + INPS together, and a surplus carries forward to the next closed year (the F24
  compensation). `debt − credit` always equals the net.
- `cash_requirement`: everything the F24s will still ask for income collected so far,
  next year's advances included. The provision is compared against this (the "gap").

The suggested provision rate is computed, not a fixed menu: each euro owes its year's load
plus next year's advances on it, minus the share this year's advances (funded from last
year) already prepay, spread over last year's revenue annualised on its months of activity.
That reproduces 55% → 40% → 30% for a June start at 78%/5%/26.23% with the 15% margin.
The second year's rate only lasts until the first declaration: from 1 July of that year
(`provision_switch_date`, fixed at 30 June, not tied to a recorded F24) the suggestion is the
steady one (load + margin, 30%), so the rate is per **issue date** (`provision_rate_on`), not
per year — the issue date, not the collection: a December first-year invoice paid in January
keeps its 55%, while its taxes still land in January's year. An explicit year rate (of the
issue year) still covers the whole year.

Collecting either links an existing income (`owns_transaction = false`, typically from
CSV) or writes one (`true`); only an owned one is retired by uncollect/delete, and its
amount follows the invoice. An F24 paid is an **`expense`** (cash basis: the tax is a debt
from the collection, a cost on the day it's paid), in the category chosen or else **"Tasse"**
(`ownership.get_or_create_taxes_category`: an existing leaf expense category of that name is
reused, a new one is `primary`). Net worth still doesn't jump: the balance and the
`tax_liability` drop together. It is not written by `create_cash_leg`, which stays for
transfers (a holding, a car). Movements recorded as transfers before this were converted
(migration `a6c2e8f41d97`). The transactions router refuses amount/date edits on those
movements and deleting any linked one.

Provision sources are `(account)` = its cash, or `(account, asset)` = that holding. An
account source is earmarked: it can't fund a savings goal (409 both ways), can't be
deleted (409), and its balance is left out of the survival budget's runway.

The planning engine runs on income **net of the taxes** (`planning.income_base` =
`income_components(...).net`): the 50/25/15/10 buckets, the savings residual, the waterfall
quota, the simulator, the survival budget's monthly income and the summary report.
`necessity.flat_rate_taxes` takes off each invoice whose income is in the base (same filters as
`income_total`, dated with that movement, at its frozen rate) `invoice_total × needed_rate_on(its
collection) + bollo`. `flat_rate.needed_rate_on` is the provision suggestion's `needed_rate`:
the year's load plus next year's advances where this year's don't cover them (a first year
≈ 45%, a steady one ≈ 24% at 78%/5%/26.23%), **before** margin and rounding and ignoring the
user's own provision rates (those say what to set aside, not what is owed). By the collection
date, not the issue date as the provision. It is an estimate: the INPS deduction and the real
advances are only in `tax_liability`, which stays what net worth uses.

The F24 movements are therefore **not spend for the plan**: `necessity.is_tax_payment` (a live
`tax_payments` row points at the movement) keeps them out of `spend_by_necessity*`, hence out of
the buckets, every average (operating-cash target, emergency fund, survival budget) and the
summary report's categories. They stay expenses in "Tasse" for the transaction list, its
summary and budgets. **Never count both** (net income and F24 as spend) **nor neither**. A
"Tasse" expense nobody recorded as a payment (IMU, an unlinked F24) is ordinary spend. It was
gross once, with the F24s as spend in their month: a month of invoices read as savings that were
the State's, June and November read as losses, and the F24s inflated the emergency fund's target
for money the provision already held. `AllocationStatus` carries `income_gross` and
`income_taxes` next to `income_total` (the net base); the client reads them as optional.

`users.work_type` only gates the UI. The API and the liability work regardless — turning
the section off must not make a real debt vanish from net worth.

### The bollo is owed on delivery, not on collection
The one non-cash-basis figure in the section. Every live invoice with `stamp_duty` owes €2
from `sdi_delivered_on` (SdI's delivery; NULL = the issue date), collected or not, and is
paid per **calendar quarter of delivery** (`tax_payments` component `stamp_duty`, kinds
`q1`–`q4`, `fiscal_year` = the quarter's year; a CHECK keeps quarters and saldo/acconti apart).
The €2 the client pays stays revenue; the €2 owed is in `tax_liability` (settled on its own in
`tax_position`) and `cash_requirement`; the plan nets it off the income with the invoice's
other taxes, and its F24 isn't spend there, like the others.

Due dates (`stamp_duty_due_date`): end of the month after the quarter, February for the fourth,
with the deferrals taken whenever allowed — Q1 < €5,000 goes with Q2, Q1 + Q2 < €5,000 with Q3
(30 November). At €2 an invoice that is always the case: 30 November and end of February.
**Every** F24 deadline (taxes too) moves to the next working day (`next_business_day`: weekends,
national holidays, Easter Monday). The Ledger keeps the bollo apart (`stamped`,
`stamp_payments`), so `payments` and every tax computation still see imposta/INPS only.

### A payment can be scheduled before it is paid
`tax_payments.status`: `scheduled` = a direct debit authorised on the AdE portal (or an F24
booked at the bank) that hasn't left the account. It moves **nothing** — no leg, not in `paid()`,
not in the debt — and `paid_on` is the expected debit date; `account_id` (required) is the account
it will hit. It only shows next to its deadline (`amount_scheduled`) and as a commitment for the
alerts. `POST /payments/{id}/execute` books it on the actual date: either it links the expense
imported from the bank (exact amount, EUR; it stays an expense, moved to the chosen category or
"Tasse" — `owns_transaction = false`) or writes the expense. `/unexecute` goes back;
unlinking (unexecute or delete) leaves a linked movement where it is: it happened.

Why not just date the leg in the future: balances sum every movement whatever its date, while the
debt drops on `paid_on`, so net worth would count it twice until then. For the same reason a
**paid** payment dated after today is a 422, and so is one without `account_id`: the debt would
drop while no balance did, and net worth would rise by the F24 (rows recorded that way before
this rule stay as they are). PATCH `account_id` moves a paid F24's own leg (same EUR, same day:
the frozen rate stays), writes the leg for one recorded without an account, and is a 409 on one
linked to an imported movement — the bank's record stays where it happened. PATCH only counts
fields whose value changed: the form sends them all back. An account with a scheduled debit or an open vehicle
deadline can't be deleted (409): the commitment would stop being watched.

### Alerts are computed on read, worded on the client
No scheduler, so `services/alerts.py` evaluates on every `GET /alerts` (the frontend keys it
under `net-worth`, which every balance-moving write already invalidates). Commitments per
account = scheduled payments + open vehicle deadlines with amount and account (not of a sold or
deleted vehicle). Margin = max(15, 20% of the commitment), in the account's currency: balance <
committed → `account_short` (every visit); < committed + margin → `account_near` (once, id carries
the amount so a new debit warns again). F24 lines due within 14 days or past, with nothing paid
**or scheduled** against them (`Deadline.is_arranged`: the estimate can differ from the
accountant's F24 by a few euro, so any booking counts as handled), vehicle deadlines in the same
window, scheduled debits past their date and unconfirmed. Alerts are structured (amounts,
names), not sentences: `lib/alerts.ts` words them so "Nascondi importi" masks the figures.
`every_visit` dismissals live in module state (back on reload), `once` in `localStorage`. The
transaction form warns while typing (`CommitmentWarning`) and never blocks.

Vehicle deadlines (`vehicle_deadlines`) are reminders, not movements: "fatto" sets `done_on` and
can create the next occurrence; the expense is an ordinary transaction. `currency` is the
account's when there is one, else the vehicle's. Deleting the vehicle retires them.

### Goals with a date; holdings as goal sources
`savings_goals.target_date` (medium-term + fixed-amount only, CHECK and 422) gives a step a
timetable in two parts: `this_month_amount` (executed giroconti + the pending suggestion, a
one-off from the surplus included), then from next month `required_monthly` (what's left
after this month / the months after it) against `monthly_pace` — what the **quota alone**
would give the goal in the same cascade once this month's suggestions are done
(`_recurring_shares`). The surplus is a stock: projected forward it would call every goal
on track. `projected_date` and `on_track` run on `monthly_pace`. The gap is taken **before**
this month's executed giroconti, so executing one doesn't change the timetable. The cascade still runs on pillar + `priority`; a goal created without one is *placed* in its
pillar (a dated one by date, nearest first; otherwise last, above an open-ended goal) and the
user reorders it inside the pillar afterwards. The goal form no longer asks for a priority.
`completed_at` closes a fixed-amount goal (bought the car): it leaves the cascade and its
sources are retired. A drained emergency fund reopens; a reached goal must not.

`savings_goal_sources.asset_id`: `(account)` = cash, `(account, asset)` = that holding, the
grain of `flat_rate_provision_sources`; a holding funds one goal, cash may fund several (see
the waterfall section), and never a goal and the provision both (409 both ways, same grain). Holdings are valued **from the caches only**
(`net_worth.cached_holding_values`: latest stored price and rate, never a fetch), which is
what lets the waterfall, the pillars and the alerts banner value them on a plain GET. No
cached price = `None` and `has_unpriced_sources`, not 0 silently.

### The cascade distributes the operating surplus, taxes first
The waterfall used to move only the month's quota (10% of net income). Now it distributes
the larger of the quota still to place **plus the tax rung's gap** and pillar 1's **surplus**
(`services/operating_cash.py`: balance of the accounts nothing claims − `operating_cash_months`
× average spend − debits scheduled from them; None without a complete month of history, so
"everything above zero" never sweeps the rent). Never the sum: the quota's money already sits
in that surplus. With a default source account the budget is capped at what it holds, since
every giroconto leaves it. The first rung is the **tax provision** (F24 requirement − what's
scheduled from other accounts − what the provision holds), before the emergency fund: it is a
debt. Its gap is owed on top of the quota, never out of it: the quota is a share of income
already net of the taxes, so drawing the provision from it would charge them twice, to the
goals. Its giroconto (`goal_id` null, `to_account_id` = a provision account) writes no
`savings_allocations` row. The pillars, the waterfall and the portfolio rules' idle cash all
read `operating_cash`, so "idle" is what the cascade finds no job for.

The stock parts (surplus, goal-account excess, tax rung) are measured **today** and only for
the **month in progress**: balances are always today's, so a tax requirement taken at the
1st missed an invoice collected on the 26th whose money was already in the balance, and
handed the State's share to the goals. A past month reads on its quota alone. The planning
page sends today's date, not the 1st, for the month in progress.

Every suggestion is meant to be executable from the cascade, one row at a time (its own "Esegui")
or the selected ones as a batch. A PAC product still to buy has "Registra acquisto": the portfolio's
own buy, prefilled with account, product, today and the latest **cached** quote (`PacProduct.last_price`,
never a fetch). The quantity is suggested only when the asset is in the base currency. "Execute" means
*record*: the app has no bank or broker connection, so the transfer and the order are made there. Without a source account in the
plan the giroconti leave from the operating account with the most cash (`source_is_fallback`),
and the client lets the user change the source per row. A goal with no account takes a
destination picked in the row: the execute item then carries both `goal_id` and
`to_account_id`, and the account is linked to the goal with the same rules as
`POST /goals/{id}/sources` (`_link_source`), in the same all-or-nothing batch. A goal that
already has an account refuses a different destination (422). Cross-currency stays manual.

### The four pillars
`services/pillars.py` (`GET /planning/pillars`): 1 operating cash = accounts no goal or
provision claims (investment accounts' idle cash goes to pillar 4 instead), target
`allocation_plans.operating_cash_months` × average **total** spend (None without a complete
month); 2 = `emergency_fund` goals; 3 = `medium_term` goals + the tax provision against
`cash_requirement` + vehicle deadlines with their monthly share; 4 = `long_term` goals + free
holdings + idle broker cash, with no target. The `free_holdings` item lists each holding
(`holdings`) so the page can assign it to a long-term goal through the sources endpoint; leaving
it unassigned is fine (it already counts in pillar 4 and in the composition). Vehicle deadlines count in `monthly_required`
but not in target/current: nothing records where their money sits.

The survival budget's **months of runway** live off pillars 1 + 2 only
(`planning.runway_cash`): operating cash − debits scheduled from those accounts + the
emergency fund (valued like the cascade) + cash above every goal's target on a goal's
account. The tax provision, medium/long-term goals' money and broker cash are out: a
dated down payment is not living money. An overdraft reads as 0 months, not negative.
The planning page always asks for it at **today**, whatever month is shown: the cash is
today's balance, and an average anchored to a past month would mix two moments.

### Portfolio composition: pillar 4 only, three sources of weights
`services/portfolio_allocation.py`. Holdings funding pillars 2–3 and the tax provision are
**out** (`excluded_value`): a money-market ETF parked for a down payment would make the
portfolio read as cautious and a target band would say "buy equities" with it. Weights per
product and dimension: the user's (`asset_exposures`, replaced per dimension, sum ≤ 100 in the
router) > `app/data/asset_exposures.json` (researched, with `as_of`, sources and notes; it
ships with the code, so no data migration) > the type's default (stock = equity, crypto and
metals = no region and currency "other": no fiat currency of their own, and gold counted as
USD would fire a dollar cap). The rest is **unclassified**, never guessed; under 90% coverage the rules
don't judge. Sectors (GICS) are over the equity part only. Regions follow MSCI's
developed/emerging split (Korea is emerging), whatever the fund's index provider says;
Vanguard reports ICB, so VWCE's sectors are the MSCI ACWI's as a proxy (said in its notes).
Currency is its own dimension, never derived from the listing currency (hedged funds). Per
user, never on `assets`, which is shared. Overlaps inside ETFs are not visible, and the UI
says so. Refresh the JSON from factsheets about yearly; >365 days is flagged as stale.

The Yahoo suggestion (`services/asset_profiles.py`) is stocks only, on click, and writes
nothing: `quoteSummary` needs a cookie + crumb kept in process memory.

### Portfolio guardrails are the user's, never preset caps
`portfolio_rules` (`target` ± tolerance on asset class/region, `max_share` incl. a single
`position`, `excess_cash`, `min_invested`), evaluated cache-only in
`services/portfolio_rules.py`. Presets fill in **targets only**, as generic weights with no
product named (a preset that picked ETFs, or one chosen for the user from a profile, would
look like personalised investment advice); caps are never preset, since "max 50% per
country" fires on a plain all-world fund. Targets are edited as a whole mix per dimension
(`PUT /planning/portfolio-rules/targets`, one commit, 0 = not stored): one rule at a time
can't go from one mix to another without crossing 100 halfway. The editor's sliders
(`lib/targets.ts`) rebalance the unlocked buckets proportionally, but only once the mix is at
100%; while it's being built a slider only sets its own value. A preset loads into the sliders
and saves nothing by itself. Idle cash = pillar 1's surplus − the tax provision's
gap − the gaps of the emergency fund and of every goal with a target + idle broker cash; invested share = pillar 4 /
(pillar 4 + idle cash). Same quantity in both, so they can't contradict each other, and
neither ever counts the tax provision or dated goals as investable. The rebalancing
suggestion splits **new money** only (this month's suggestions to every pillar-4 goal, the
residual and the PACs alike): selling realises gains and ETF losses can't offset
ETF gains.

Plan alerts (`services/plan_alerts.py`, imported lazily by `alerts.build_alerts`): goal
overdue / due within 14 days / behind schedule / dated within 3 years but ≥ 50% equity or
crypto; broken rules; buying while the emergency fund is short; stale weights. All `once`
with the month (or the date) in the id: allocations move with prices daily and a banner
that returned on every visit would be dismissed unread.

### Reports: computed on demand, from the screens' own code
`GET /reports/{transactions,summary,net-worth,flat-rate}` (`services/reports/`), JSON for the
printable page and `format=csv` for a spreadsheet. No table, no history of generated reports: a
closed period reads the same every time because the amounts underneath are frozen at write time.
Every figure comes from the code the screens use, never a second implementation:

- **Movements**: `services/transaction_filters.py` holds the list's filters, shared with
  `GET /transactions`. With one account and no other filter it is a statement (opening, running
  and closing balance); the balances always cover every movement of the account. Over 10,000 rows
  is a 422 (narrow the period).
- **Summary**: `planning.allocation_between` (the planning page's allocation, over any range) and
  `necessity`'s spend/income aggregates, so repayments and advances aren't income, P.IVA
  income counts net of its taxes (the F24s aren't spend) and spend is the own share net of
  returns. A past period is measured against the percentages it had (see the plan's versions).
  The year's month-by-month table calls the same functions per month, on purpose, rather than a
  second GROUP BY that could drift.
- **Net worth on a date**: `services/net_worth_timeline.py` is the `/portfolio/history` loop,
  moved out of the router with a per-line detail. The chart and the report share it, so the
  point drawn on a day and the report of that day are one number. It uses the latest daily
  close on or before the date, not `/net-worth`'s live quote: today's report can differ from the
  dashboard by the day's move. Unpriced positions are `None` and left out of the totals.
  Patch quote functions at `app.services.net_worth_timeline` in tests (import site).
  CoinGecko's history is asked only for the last 364 days (`COINGECKO_HISTORY_DAYS`): a range
  reaching further back is refused whole, and the "Tutto" chart used to lose every crypto price.
  On the current day a short range gets hourly points and a long one daily ones, so the report
  and the chart can differ by the intraday move; closed days match.
- **P.IVA year**: `services/flat_rate_views.py` (summary, invoices, F24s), moved out of the
  flat-rate router; the "Fatture" page and the report read the same responses. Available
  whatever `work_type`, like the API; only the index hides it.

**CSV**: `;` separator, decimal comma (always at least two decimals), UTF-8 with BOM, so it opens
by double click in an Italian Excel. Long format (section, item, amount, …) rather than blocks
with different columns. Text cells starting with `= + - @` (or a tab/CR) are prefixed with `'`:
descriptions come from bank CSVs and would otherwise run as formulas. Amounts are **not** masked
by "Nascondi importi" (an explicit download, like the GDPR export); the page is, via `format.ts`.
**Print**: Tailwind `print:` variants hide the app chrome, and `index.css` resets the dark
palette to the light one inside `@media print`. The report catalog and its wording live in the
client (`lib/reports.ts`), as alerts' wording does.

### CSV import is two-step, preview lives in memory
`POST /transactions/import` parses and returns a preview with per-row flags (`is_parsable`, `is_duplicate`); `POST /transactions/import/confirm` commits only the selected rows. The preview is held in a process-local dict with a 15-minute TTL — **this breaks with more than one backend replica**. Move it to Redis before scaling out, not to a DB table.

Duplicate detection is a heuristic (same account + date + amount + currency); the user makes the final call in the preview.

### Exchange rate source
Frankfurter, at `https://api.frankfurter.dev/v1` (the old `.app` domain 301-redirects; `httpx` needs `follow_redirects=True`). Fiat only — phase 3 crypto needs a different source. Rates are cached per `(from, to, date)` in `exchange_rates`.

## Testing

- Each test runs inside a transaction that's rolled back afterwards — no manual cleanup, no cross-test leakage.
- The session joins it with `join_transaction_mode="create_savepoint"`, so a handler's own
  `commit()`/`rollback()` acts on a SAVEPOINT. Without it a handler's commit looked like a
  no-op and its rollback tore down the test — which is how a non-atomic batch endpoint went
  unnoticed.
- `get_db` is overridden so requests made through `TestClient` see the test's own session.
- Exchange rate lookups are monkeypatched in cross-currency tests; tests never hit the network.
  Monkeypatch binds to the **import site**: holding valuation reads `get_rate` from
  `services/net_worth.py`, while the portfolio router converts its own cash leg — patch
  whichever one the code under test actually goes through.
- `db_test` uses a named volume. If it ever ends up with `alembic_version` present but no tables (Alembic thinks it's migrated, so `upgrade head` does nothing), run `make test-reset-db`.

## Frontend conventions

- Navigation (`components/layout/`): one grouped list (`navigation.ts:useNavGroups`) feeds
  the desktop sidebar (lg+, collapsible to icons, remembered in `localStorage`; it starts
  collapsed below 1280 px), the phone's tab bar (the four `TAB_PATHS`) and its "Altro" sheet.
  A new page is one entry there. The email shows only inside the account menu: a top bar with
  ten sections and the address overlapped at laptop widths. Categories sit under
  "Impostazioni", accounts under "Patrimonio". Below lg the top bar shows the page name, so
  `PageHeader` hides its `<h1>` visually there; keep both on the same breakpoint.
- Access token lives in memory only; refresh token in `localStorage`. On page load `AuthContext` silently exchanges the refresh token for a new pair before rendering protected routes.
- The axios interceptor retries a 401 once after refreshing, and **queues** concurrent requests during an in-flight refresh — firing parallel refreshes would race against backend rotation and fail.
- Mutations invalidate the whole resource query key rather than hand-patching the cache. Fine at this scale.
- Amounts arrive as strings (Decimal) — `Number()` them only for display math.
- The transaction form takes a positive number; the sign is applied from `type` (expense → negative) on submit.
- "Nascondi importi" (`users.hide_amounts`, PATCH `/auth/me`) is masked inside `lib/format.ts`
  (`formatAmount`/`formatMoney`/`formatCompact`/`formatQuantity`), so new call sites get it for
  free — never format an amount around them. The flag is module state set by `AuthProvider`;
  `AppLayout` re-keys the `<Outlet>` on toggle so already-rendered pages pick it up.
  Percentages stay visible. Input fields in edit forms show raw values on purpose.
- The planning UI speaks in **pillars**: "cascata" and "gradino" are not user-facing words.
  There is one section, "I quattro pilastri" (`PillarsSection`): each pillar with its goals and,
  under each goal, this month's suggested giroconti; the tax provision sits in pillar 3 but is
  labelled as served before every pillar. A goal's kind is its "Pilastro", and "priorità" only
  means the order inside one pillar. Code keeps `waterfall`/`rung`/`steps`.
- Long "how this works" explanations go behind a lightbulb (`components/ui/Tip.tsx`, a fixed
  bubble — spans only, so it fits inside a `<p>`), with at most a short line left visible.
  Warnings, anything the user must act on, empty states, destructive confirmations, legal
  pages and the "not investment advice" note stay in plain sight.

## Conventions

- Comments explain **why**, not what. If a line looks wrong but isn't, say why it's there.
- New domain routers follow `accounts.py`: a `_get_owned_*` helper that enforces ownership + soft-delete filter in one place, used by every handler that touches a single row.
- Aggregations go in SQL (`GROUP BY`), not Python.
- API errors use the `{"error": {"code", "message", "details"}}` envelope from `main.py`'s handlers.
- Frontend types in `types/index.ts` are hand-maintained against the Pydantic schemas — update both together.
