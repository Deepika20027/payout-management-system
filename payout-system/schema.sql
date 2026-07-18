-- =====================================================================
-- User Payout Management System — Relational Schema (PostgreSQL dialect)
-- =====================================================================

CREATE TABLE users (
    id          VARCHAR(64) PRIMARY KEY,
    name        VARCHAR(255),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE brands (
    id      VARCHAR(64) PRIMARY KEY,
    name    VARCHAR(255) NOT NULL
);

CREATE TYPE sale_status AS ENUM ('pending', 'approved', 'rejected');

CREATE TABLE sales (
    id                VARCHAR(64) PRIMARY KEY,
    user_id           VARCHAR(64) NOT NULL REFERENCES users(id),
    brand_id          VARCHAR(64) NOT NULL REFERENCES brands(id),
    earning           NUMERIC(12, 2) NOT NULL CHECK (earning >= 0),
    status            sale_status  NOT NULL DEFAULT 'pending',
    advance_paid      NUMERIC(12, 2) NOT NULL DEFAULT 0,
    advance_paid_at   TIMESTAMPTZ,
    reconciled_at     TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Speeds up the advance-payout batch job's core query:
--   SELECT * FROM sales WHERE status = 'pending' AND advance_paid_at IS NULL
CREATE INDEX idx_sales_advance_eligible
    ON sales (status, advance_paid_at)
    WHERE status = 'pending' AND advance_paid_at IS NULL;

CREATE INDEX idx_sales_user ON sales (user_id);

CREATE TYPE transaction_type AS ENUM ('ADVANCE', 'FINAL_ADJUSTMENT', 'WITHDRAWAL');
CREATE TYPE transaction_status AS ENUM ('INITIATED', 'COMPLETED', 'FAILED', 'CANCELLED', 'REJECTED');

-- The append-only ledger. Every rupee credited or debited from a user's
-- balance has exactly one row here explaining why. Never UPDATE the
-- `amount` column after insert -- only `status` moves through its state
-- machine (INITIATED -> COMPLETED | FAILED | CANCELLED | REJECTED).
CREATE TABLE payout_transactions (
    id          VARCHAR(64) PRIMARY KEY,
    user_id     VARCHAR(64) NOT NULL REFERENCES users(id),
    sale_id     VARCHAR(64) REFERENCES sales(id),   -- NULL for WITHDRAWAL rows
    type        transaction_type NOT NULL,
    amount      NUMERIC(12, 2) NOT NULL,             -- signed: + credit / - debit
    status      transaction_status NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_txn_user ON payout_transactions (user_id);
CREATE INDEX idx_txn_user_type_status ON payout_transactions (user_id, type, status);

-- One row per user: the current withdrawable balance, and the last time a
-- withdrawal actually COMPLETED (this, not the request time, is what the
-- 24h cooldown is measured against — see DESIGN.md, Question 2).
CREATE TABLE user_balances (
    user_id                        VARCHAR(64) PRIMARY KEY REFERENCES users(id),
    withdrawable_balance           NUMERIC(12, 2) NOT NULL DEFAULT 0,
    last_completed_withdrawal_at   TIMESTAMPTZ,
    updated_at                     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Note on negative balances: withdrawable_balance is intentionally NOT
-- constrained to >= 0 at the schema level. A sale that is rejected after
-- its advance was already withdrawn produces a negative adjustment
-- (Business Rule 2, Case 2), which nets out against the user's future
-- earnings rather than requiring an immediate clawback. See DESIGN.md
-- "Trade-offs" for the reasoning.
