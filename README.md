# PaySplit

A salary splitter. Salary arrives in a dedicated virtual account; PaySplit splits it automatically (monthly) or on
demand into wallets and bank beneficiaries by priority, on a double-entry ledger, with KYC gating, receipts and statements.

Everything runs against **sandbox/test modes only** (Paystack test keys, Didit sandbox). No real money moves.

```
frontend/   React + Vite + TypeScript + Tailwind (customer app and /admin portal)
backend/    FastAPI + SQLAlchemy 2 + Alembic, PostgreSQL (Neon)
docs/       DECISIONS.md (decision log + tool-choice write-up)
```

## Architecture (one page)
```
Browser (React) --JWT--> FastAPI  api/v1/*  (thin: auth, validation, ownership checks)
                              |
                              v
                        services/*   the business logic
   allocation_engine  (pure function: salary + rules -> plan; no DB, no network)
   split_service      (locks the salary account, applies a plan as ONE ledger entry + execution record)
   ledger_service     (double-entry postings; balances are SUM()s, never stored)
   transfer_service   (pays beneficiaries; deterministic reference = safe to retry; verifies with Paystack first)
   scheduler          (APScheduler sweep: missed splits, pending payouts, payday reminders)
                              |
              providers/*  Paystack (DVA, transfers, verify)  ·  Didit (KYC)  ·  Brevo (email)
                              |
                        PostgreSQL  (row locks, partial unique indexes, CHECKs, append-only ledger triggers)

Money path:  Paystack charge.success --(HMAC verified, re-verified with Paystack)--> salary credit (unique reference)
             --> auto split (unique per user+cycle) --> wallet credits (internal) + CLEARING --> payouts --> transfer.* webhooks
```
The core (engine, ledger, scheduler) never imports a provider SDK; providers sit behind interfaces: one `PaymentProvider`
(`providers/paystack.py`: bank lookup, verify a payment, collection accounts, transfers; chosen in `get_payment_provider()`)
and `VerificationProvider` for KYC, so swapping Paystack or Didit is a new adapter.

## Live API documentation
Interactive OpenAPI (Swagger UI) for every endpoint: **https://paysplit-bdxj.onrender.com/docs**
(the free Render instance sleeps when idle, so the first request can take about a minute).

## Run it locally

**Backend** (Python 3.12)
```bash
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env            # fill in: DATABASE_URL, JWT_SECRET_KEY (>=32 bytes), PAYSTACK_SECRET_KEY (sk_test_...),
                                # DIDIT_*, BREVO_API_KEY / EMAIL_FROM
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload      # http://localhost:8000/docs  (OpenAPI; only served when APP_ENV=development)
```

**Frontend**
```bash
cd frontend && npm install && npm run dev    # http://localhost:5173
```
Set `VITE_API_URL` if the API is not on `http://localhost:8000`.
An offline demo (fake account, local-only money) exists for **local development only**: it is on under `npm run dev`
and OFF in production builds unless `VITE_ENABLE_DEMO=true` is set on purpose. A deployed app never shows fake data.

| Frontend variable | Purpose |
|---|---|
| `VITE_API_URL` | API base URL (default `http://localhost:8000/api/v1`) |
| `VITE_SENTRY_DSN` | Optional browser error tracking |
| `VITE_ENABLE_DEMO` | `true` = allow the offline demo outside dev. Leave unset in production. |

| Key backend variable | Purpose |
|---|---|
| `APP_ENV` | `development` for local work. **Defaults to production-safe**: simulated pay-ins, `/docs` and localhost CORS are only on for `development`/`test`/`sandbox`. |
| `JWT_SECRET_KEY` | At least 32 random bytes; the API refuses to start without it |
| `DATABASE_URL`, `PAYSTACK_SECRET_KEY`, `DIDIT_*`, `BREVO_API_KEY`, `EMAIL_FROM` | Providers (see `backend/.env.example`) |
| `RATE_LIMIT_STORAGE_URI` | `memory://` is per-process; use Redis if you run several instances |

**Webhooks** (Paystack, Didit) must reach your machine: `ngrok http 8000`, then set the Paystack test webhook to
`https://<tunnel>/api/v1/webhooks/paystack` and the Didit webhook to `.../api/v1/webhooks/didit`.

**First admin**: `cd backend && ADMIN_EMAIL=you@example.com .venv/bin/python -m scripts.create_admin` (prompts for the password) (there is no public admin sign-up), then sign in at `/admin`.

**Docker**: `docker build -t paysplit-api backend && docker run --env-file backend/.env -p 8000:8000 paysplit-api`
(migrations run on start).

## Tests
```bash
cd backend && .venv/bin/pytest -q     # 250+ tests; the Postgres suites start a throw-away local cluster (initdb/pg_ctl)
cd frontend && npm test && npm run build
```
Postgres integration tests only ever run against a **local** database (a hard guard refuses remote hosts); they skip if no
PostgreSQL binaries are present. Set `PAYSPLIT_TEST_PG_URL` to use your own local server.

## How the hard parts are handled
| Concern | Approach |
|---|---|
| Money | Integer kobo everywhere (`BigInteger`); percentages are integers; no floats. |
| Ledger | Double-entry: `journal_entries` + immutable `ledger_lines`; balances are derived, never stored. Reversals are new entries. |
| Allocation | Pure function (`allocation_engine.py`): priority then created-at, percentages on the original salary, a rule is skipped (never part-paid) when it cannot be fully funded. |
| Idempotency | Unique journal references, unique `(user, pay cycle)` auto-run index, deterministic `pspl_<id>` transfer references, `SELECT … FOR UPDATE`, `Idempotency-Key` on pay-ins. Proven under real concurrency in `tests/test_idempotency.py`. |
| Webhooks | HMAC-SHA512 (Paystack) / HMAC-SHA256 + timestamp (Didit) verified before use; `charge.success` is re-verified with Paystack before crediting; transfer events never regress a finished payout. |
| Scheduler | APScheduler sweep: recovers missed auto-splits, sends pending payouts, payday reminders; guarded by a DB advisory lock so two instances never double-run. |
| KYC | `VerificationProvider` port with a Didit adapter; enforced in the API (not just the UI): unverified users can configure, not disburse. Per-transfer limit for verified users (`MAX_SINGLE_TRANSFER_KOBO`). |
| Reconciliation | `GET /api/v1/admin/reconciliation`: every journal entry balances, no negative balances, successful records have ledger entries, stuck payouts, and our status vs Paystack's own record. |
| Security | argon2 passwords, JWT, rate limits on auth/reset/sensitive routes, audit log, masked PII, secrets only in env, reset codes stored as HMAC digests and burned after 5 wrong tries. |
| Two-step sign-in | Optional per user: an emailed 6-digit code after the password (single use, expires, burned after 5 wrong tries). Turning it on first proves the email works. |
| Privacy | `GET /api/v1/me/export` (JSON), `POST /api/v1/me/close` (records retained, money must be moved out first). |
| Observability | JSON logs with request ids (no bodies/PII), Sentry on the API (`SENTRY_DSN`) and the web app (`VITE_SENTRY_DSN`), both scrubbing bodies, headers and query strings, `GET /api/v1/health` (checks the database). |

## Submission checklist (fill in before sending)
- [ ] Live URL (web): _add after deploying to Vercel_
- [x] Live API: https://paysplit-bdxj.onrender.com (health: `/api/v1/health`)
- [x] API documentation (OpenAPI / Swagger UI): https://paysplit-bdxj.onrender.com/docs
- [ ] Demo video (3-5 min): _add the link after recording_
- [ ] Tool-choice write-up: `docs/DECISIONS.md`

## Known limits (be upfront)
- Transfer webhooks that arrive while that payout is being sent wait for it (they are never dropped); a Paystack "balance too low" refusal leaves the payout Pending and is retried, it does not fail the user's payout.
- No monthly-summary email job yet and no phone-number OTP; password policy is length-based (12+ characters).
- Rate limits are per-process (`memory://`); behind a load balancer with several instances, point `RATE_LIMIT_STORAGE_URI` at Redis.
- Paystack **test mode** allows only 3 real account-name lookups per day; bank payouts to real accounts stay *Pending* until it resets.
- Transfer fees are recorded as 0 (test mode charges none).
- The admin "test pay-in" and the customer "simulate pay-in" credit through the same code as the real webhook but are labelled
  **SANDBOX** and are refused unless `APP_ENV` is an explicit development/test value; a real Paystack `charge.success` needs a transfer from Paystack's demo bank app.
- Push/SMS notifications are stored as preferences only; in-app and email are delivered. Two-step sign-in covers customer accounts, not the admin portal.
- Access tokens are short-lived (30 min) but revocable: a password change, reset or account closure bumps `users.token_version` and ends every session.
- International KYC uses the same hosted Didit flow; only the Nigeria BVN/NIN path was exercised.
