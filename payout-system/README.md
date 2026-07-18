# User Payout Management System

A Low-Level Design + working Python implementation for the SDE Intern
assignment (User Payout Management System — advance payouts, reconciliation,
withdrawal restrictions, failed payout recovery).

No external dependencies. Pure Python 3.8+ standard library.

## Structure

```
payout-system/
├── DESIGN.md                  # full LLD write-up: entities, class design,
│                               # rule-by-rule reasoning, trade-offs, edge cases
├── schema.sql                 # relational DB schema (PostgreSQL dialect)
├── api.py                     # PayoutAPI — one method per REST endpoint
├── demo.py                    # runnable walkthrough, reproduces the PDF's
│                               # worked example end-to-end
├── test_payout_system.py      # unit tests for every business rule
└── src/
    ├── models.py               # Sale, PayoutTransaction, UserBalance, enums
    ├── repositories.py         # in-memory data access layer
    ├── services.py             # AdvancePayoutService, ReconciliationService,
    │                            # WithdrawalService (all business logic)
    └── exceptions.py           # domain-specific errors
```

## Run the demo

```bash
python3 demo.py
```

This reproduces the exact example from the assignment PDF (3 sales of ₹40
each → 10% advance → 1 rejected + 2 approved on reconciliation → sum of
adjustments = ₹68, matching the PDF), then walks through the withdrawal
restriction and Question 2's failed-payout recovery.

## Run the tests

```bash
python3 -m unittest test_payout_system.py -v
```

12 tests covering: advance payout correctness and idempotency, both
reconciliation cases from the PDF, the full worked example, the 24h
withdrawal restriction, insufficient-balance handling, and all three
recovery paths (FAILED / CANCELLED / REJECTED withdrawals).

## Mapping back to the assignment

| Assignment section | Where it lives |
|---|---|
| Business Rule 1 (Advance Payout) | `src/services.py` → `AdvancePayoutService` |
| Business Rule 2 (Final Payout Calculation) | `src/services.py` → `ReconciliationService` |
| Business Rule 3 (Withdrawal Restrictions) | `src/services.py` → `WithdrawalService.request_withdrawal` |
| Question 2 (Failed Payout Recovery) | `src/services.py` → `WithdrawalService.update_withdrawal_status` |
| Database schema | `schema.sql` |
| Class design | `DESIGN.md` §3, and `src/*.py` |
| APIs/endpoints | `DESIGN.md` §8, `api.py` |
| Edge cases | `DESIGN.md` §9 |
| Design decisions & trade-offs | `DESIGN.md` throughout, called out explicitly per rule |

## Publishing to GitHub

```bash
cd payout-system
git init
git add .
git commit -m "User Payout Management System — LLD + implementation"
git branch -M main
git remote add origin <your-empty-github-repo-url>
git push -u origin main
```

Make sure the repo is set to **Public** before sharing the link, per the
assignment's submission instructions.
