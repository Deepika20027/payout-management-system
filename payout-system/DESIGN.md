# User Payout Management System — Low-Level Design

## 1. Problem Restated

Affiliate sales flow through two stages:

1. **Pending** → the system immediately advances the user 10% of the sale's
   earning, before anyone has verified the sale is legitimate.
2. **Reconciliation** → an admin later marks each sale `approved` or
   `rejected`. The system then settles the difference between what was
   already advanced and what the user is actually entitled to.

On top of that, users can withdraw their balance, but only once every 24
hours, and if a withdrawal fails/is cancelled/is rejected downstream, the
money must return to their balance so they can try again.

## 2. Entities & Relationships

```
User (1) ────────< (many) Sale
User (1) ────────< (many) PayoutTransaction
User (1) ──────── (1) UserBalance
Sale (1) ──────── (0..1) PayoutTransaction   [ADVANCE / FINAL_ADJUSTMENT]
```

- **Sale** — one affiliate sale. Tracks its own `status`, how much advance it
  has paid out (`advance_paid`), and *when* (`advance_paid_at` — this
  timestamp, not a boolean, is what makes the advance job idempotent).
- **PayoutTransaction** — an **append-only ledger row**. Every rupee that
  moves in or out of a user's balance is backed by exactly one row here,
  tagged with a `type` (`ADVANCE`, `FINAL_ADJUSTMENT`, `WITHDRAWAL`) and a
  `status` (`INITIATED → COMPLETED | FAILED | CANCELLED | REJECTED`). This
  is what gives the system an audit trail and is what Question 2's recovery
  flow hooks into.
- **UserBalance** — one row per user: `withdrawable_balance` plus
  `last_completed_withdrawal_at`, which drives the 24-hour rule.

Full DDL is in `schema.sql`.

## 3. Class Design

```
SaleRepository              UserBalanceRepository           PayoutTransactionRepository
  add(sale)                   get(user_id)                    add(txn)
  get(sale_id)                lock_for(user_id)                get(txn_id)
  list_by_user(user_id)       save(balance)                    list_by_user(user_id)
  list_advance_eligible()

AdvancePayoutService                  ReconciliationService              WithdrawalService
  run_for_sale(sale)                    reconcile(sale_id, status)         request_withdrawal(user_id, amount)
  run_batch(user_id=None)                                                  update_withdrawal_status(txn_id, status)
```

Each service takes repositories as constructor arguments (dependency
injection) — this is what makes `test_payout_system.py` able to spin up a
fully isolated in-memory system per test with no shared state, and is what
would let the in-memory repositories be swapped for SQL-backed ones without
touching a line of business logic.

`api.py`'s `PayoutAPI` class wires everything together and exposes one
method per REST endpoint — see section 5.

## 4. Business Rule 1 — Advance Payout

**Rule:** every pending sale gets 10% of its earning advanced, exactly once,
no matter how many times the batch job runs.

**Design decision — idempotency via a timestamp, not a boolean flag.**
`Sale.advance_paid_at` doubles as *both* the idempotency guard and useful
audit data (when did the advance happen). `Sale.is_advance_eligible` is
`status == PENDING and advance_paid_at is None`.

**Design decision — double-checked locking.** The batch job first *reads*
eligible sales without holding any lock (cheap, lets us query many sales at
once), but the moment it's about to mutate a specific sale it acquires that
user's lock and **re-checks eligibility** before crediting anything. This
matters because two overlapping runs of the job (e.g. a retry fired while
the first run was still in flight) could otherwise both see the same sale as
eligible before either had a chance to mark it paid — a classic
check-then-act race. Re-checking under the lock closes that window.

**Why a per-user lock, not one global lock?** Advances for different users
are completely independent. A single global lock would serialize the entire
batch job across all users, which doesn't scale. A lock per `user_id` gives
correctness for a given user's balance while letting unrelated users'
advances run fully in parallel.

## 5. Business Rule 2 — Final Payout Calculation

**Rule:**
- Approved sale → user keeps `earning - advance_paid`.
- Rejected sale → user owes back `advance_paid` (a negative adjustment).

**Design decision — signed ledger amounts, not two separate concepts.**
Rather than modeling "payout" and "clawback" as different things, a
`FINAL_ADJUSTMENT` transaction is just a signed amount:
`earning - advance_paid` for approved (positive), `-advance_paid` for
rejected (negative). The balance update code (`_credit`) doesn't need to
know or care which case it is — it just adds a signed number. This keeps
the reconciliation logic to one code path instead of two.

**Design decision — a sale can only be reconciled once.** `reconcile()`
raises `InvalidSaleStateError` if the sale isn't currently `PENDING`. This
stops an admin's retried/duplicated reconciliation request (e.g. a form
double-submit, or a retried webhook) from adjusting the same sale's payout
twice.

**Trade-off — negative balances are allowed.** If a user has already
withdrawn their advance and the sale is later rejected, the clawback pushes
their `withdrawable_balance` negative. The alternative would be to actively
claw back real money from the user's bank account, which is operationally
painful (reversals, disputes, non-cooperative users) and outside the scope
of a payout ledger. Letting the balance go negative and net out against
future earnings is the standard approach in affiliate/ad-network payout
systems. The trade-off: a user with a large negative balance simply can't
withdraw again until future approvals bring them back to positive — which
is enforced naturally by `WithdrawalService` (see below).

## 6. Business Rule 3 — Withdrawal Restriction (max 1 per 24h)

**Design decision — the cooldown is measured from the last *COMPLETED*
withdrawal, not the last *requested* one.** This single choice is what makes
Question 2 (failed payout recovery) fall out almost for free: a withdrawal
that ends up `FAILED`/`CANCELLED`/`REJECTED` never sets
`last_completed_withdrawal_at`, so it never starts a cooldown, so the user
can immediately try again — without any special-case code for "this is a
recovery attempt, skip the normal rule."

**Design decision — funds are reserved immediately at request time**, not
only when the withdrawal completes. `request_withdrawal` debits the balance
the moment a withdrawal is `INITIATED`. This prevents the same rupee from
being withdrawn twice while a withdrawal is still in flight (e.g. the user
double-clicks "withdraw," or requests a second withdrawal while the first
hasn't yet been confirmed by the payment gateway).

## 7. Question 2 — Failed Payout Recovery

`WithdrawalService.update_withdrawal_status()` is the single entry point a
payment gateway webhook (or an admin) would call to report an outcome:

- `COMPLETED` → money left the system for good; start the 24h clock.
- `FAILED` / `CANCELLED` / `REJECTED` → credit the reserved amount back to
  `withdrawable_balance`; the clock never started.

A transaction can only be resolved once (`INITIATED → <terminal state>`);
resolving an already-terminal transaction raises
`InvalidTransactionStateError`, protecting against duplicate/replayed
webhook deliveries silently double-crediting a user.

## 8. API / Endpoints

| Method | Path                                   | Purpose                                          |
|--------|-----------------------------------------|---------------------------------------------------|
| POST   | `/sales`                                | Create a new (pending) sale                       |
| POST   | `/jobs/advance-payout`                  | Trigger the advance-payout batch job               |
| POST   | `/admin/sales/{sale_id}/reconcile`      | Admin marks a sale approved/rejected               |
| POST   | `/users/{user_id}/withdrawals`          | User requests a withdrawal                         |
| POST   | `/withdrawals/{txn_id}/status`          | Gateway/admin reports COMPLETED/FAILED/CANCELLED/REJECTED |
| GET    | `/users/{user_id}/balance`              | Current withdrawable balance                       |
| GET    | `/users/{user_id}/sales`                | List a user's sales                                |
| GET    | `/users/{user_id}/transactions`         | Full ledger for a user                             |

`api.py` implements these as plain methods on `PayoutAPI`; wrapping them with
Flask/FastAPI routes is a thin, mechanical layer on top (not included, to
keep the reviewer's setup to zero `pip install`s).

## 9. Edge Cases & Failure Scenarios Handled

| Scenario | Handling |
|---|---|
| Advance-payout job runs twice (or concurrently) on the same sale | `advance_paid_at` timestamp + double-checked per-user lock → no double advance |
| Admin reconciles the same sale twice | `InvalidSaleStateError` — a sale must be `PENDING` to be reconciled |
| Sale is reconciled *before* the advance job ever ran | `advance_paid` defaults to `0`; final adjustment = full earning; sale is no longer `PENDING` so the advance job skips it |
| Withdrawal requested for more than the available balance | `InsufficientBalanceError` |
| Two withdrawal requests race for the same user | Serialized via the user's lock; the second sees the already-reserved (lower) balance |
| A withdrawal fails/cancels/rejects downstream | Amount credited back; 24h cooldown never started (Question 2) |
| A webhook reports the same withdrawal's status twice | `InvalidTransactionStateError` — only `INITIATED` transactions can transition |
| Rejected sale after its advance was already withdrawn | Balance goes negative; withdrawals blocked until it's positive again (see trade-off in §5) |
| Floating point rounding on 10% of an odd earning value | All money uses `Decimal` with 2-decimal-place quantization (`ROUND_HALF_UP`), never `float` |
| A user with zero sales requests a withdrawal | `InvalidAmountError` / `InsufficientBalanceError` depending on the amount requested |

## 10. Why In-Memory Repositories for the Submission

The repositories (`SaleRepository`, `UserBalanceRepository`,
`PayoutTransactionRepository`) are implemented with plain Python dicts so
the whole system runs with `python demo.py` — no database, no `pip install`.
Every repository method is written exactly the way it would be if backed by
SQL (`schema.sql` mirrors the tables 1:1, including the indexes the
in-memory version doesn't need but a real deployment would). Swapping in
`psycopg2`/`SQLAlchemy` would only touch `repositories.py`; `services.py`,
`api.py`, and all tests are unaffected.
