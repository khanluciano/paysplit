# Decision log and tool-choice write-up

## Decision log (one line each, newest last)
- **Integer kobo, never floats** — float rounding makes balances drift; `BigInteger` + integer percents are exact.
- **Double-entry ledger, derived balances** — a balance that can only be computed from immutable lines can't silently disagree with history.
- **Allocation engine is a pure function** — no DB/provider imports, so priority, rounding and skip rules are unit-testable in isolation.
- **Rule skipped, never part-paid** — PRD FR-19; predictable and explainable to the user.
- **A wallet target caps allocations (product decision, differs from PRD FR-10)** — a rule never pushes a wallet past its target; the excess stays in the salary account, and a full wallet's rule is skipped as "Wallet target reached". The cap is applied inside the engine, so money it frees is available to later rules.
- **Percentages use the original salary** — PRD FR-15; the base doesn't shrink as earlier rules run.
- **One rule per destination, enforced by a DB unique constraint** — the UI hint isn't enough; concurrent requests return 409.
- **Unique `(user, pay cycle)` index for automatic runs** — a partial unique index makes a duplicate monthly run impossible, whatever the scheduler or webhook does.
- **Deterministic transfer reference `pspl_<txn id>`** — a retry hits the same Paystack reference, so it can never pay twice; uncertain results are verified before any retry.
- **Money held in a CLEARING account while a bank transfer is pending** — the salary balance is honest, and failure/reversal posts a compensating entry.
- **Verify `charge.success` with Paystack before crediting** — a leaked webhook secret still can't mint money.
- **Row lock + `populate_existing` on contended rows** — Postgres concurrency tests caught a stale-identity-map double DVA provision.
- **Email in BackgroundTasks, after the response** — a slow email provider must never delay a webhook 200 or fail a credit.
- **Reset codes: HMAC digests, single-use, 5 attempts, generic responses** — no account enumeration, no brute force of a 6-digit code.
- **Customer and admin resets are separate flows** — a customer code can never reset an admin and vice versa.
- **Backend is the authority on KYC and limits** — the UI only explains; every restricted route re-checks.
- **Admin pay-in is SANDBOX-labelled and off in production** — test activity must never look like a live salary receipt.
- **Reconciliation is read-only** — it reports mismatches for a human; automatic "fixes" to money are riskier than a visible alert.

## Tool choices and why
| Area | Choice | Why (and what I'd weigh against) |
|---|---|---|
| API | FastAPI | Typed request/response models, OpenAPI for free (the scope's contract), async webhooks. |
| ORM / migrations | SQLAlchemy 2 + Alembic | Explicit constraints/locks/partial indexes; versioned migrations. |
| Database | Neon PostgreSQL | Real Postgres (row locks, partial unique indexes, CHECKs) that persists on a free tier, no cold-start DB. SQLite can't demonstrate the concurrency guarantees, so integration tests run on a local Postgres. |
| Payments | Paystack test mode | Dedicated virtual accounts, transfers and signed webhooks in one sandbox; matches the Nigerian rail. |
| KYC | Didit (sandbox) behind a `VerificationProvider` port | Free sandbox with hosted identity + liveness and a signed webhook. Swapping to Dojah/Smile ID means a new adapter, nothing else. (The build plan suggested Dojah; Didit was available and the port keeps that reversible.) |
| Email | Brevo | Free transactional tier and a simple HTTP API; behind a small provider class. |
| Scheduling | APScheduler | In-process, no extra infra; DB advisory lock + unique cycle key make it safe with several instances. |
| PDF | ReportLab | Receipts and statements without a headless browser. |
| Passwords / tokens | argon2-cffi, PyJWT | Memory-hard hashing; short-lived stateless tokens (trade-off: no server-side revocation). |
| Rate limiting | slowapi | Per-route limits on auth, reset and pay-in routes. |
| Frontend | React + Vite + TypeScript + Tailwind | Fast dev loop, typed API client, utility CSS for the Figma-derived design. |
| Tests | pytest, vitest | pytest with an ephemeral local Postgres for concurrency; vitest for the API client/state logic. |
| Hosting (suggested) | Render (API) + Vercel (web) | Free tiers; the Dockerfile runs migrations on start. Free Render sleeps: open it before a demo. |
