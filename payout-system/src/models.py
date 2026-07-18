"""
Core domain entities for the User Payout Management System.

Money is always represented with `decimal.Decimal`, never `float`. Floats
introduce silent rounding errors (0.1 + 0.2 != 0.3) which is unacceptable
when the numbers represent real currency owed to real users.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Optional
import itertools
import uuid


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# --------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------

class SaleStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class TransactionType(str, Enum):
    ADVANCE = "ADVANCE"                    # 10% advance payout on a pending sale
    FINAL_ADJUSTMENT = "FINAL_ADJUSTMENT"  # credit/debit applied at reconciliation
    WITHDRAWAL = "WITHDRAWAL"              # user pulling money out of their balance


class TransactionStatus(str, Enum):
    INITIATED = "INITIATED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


# Terminal states for a WITHDRAWAL transaction that mean "money did not
# reach the user" and must therefore be credited back.
RECOVERABLE_STATUSES = {
    TransactionStatus.FAILED,
    TransactionStatus.CANCELLED,
    TransactionStatus.REJECTED,
}


# --------------------------------------------------------------------------
# Entities
# --------------------------------------------------------------------------

@dataclass
class Sale:
    id: str
    user_id: str
    brand: str
    earning: Decimal
    status: SaleStatus = SaleStatus.PENDING
    advance_paid: Decimal = Decimal("0")
    advance_paid_at: Optional[datetime] = None
    reconciled_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=utcnow)

    @property
    def is_advance_eligible(self) -> bool:
        # Guards double-advance even if the batch job is (re)run many times.
        return self.status == SaleStatus.PENDING and self.advance_paid_at is None


@dataclass
class PayoutTransaction:
    """An immutable-once-written ledger row.

    We never mutate the `amount` of a transaction after creation -- we only
    ever move it through a status state machine. This keeps the ledger
    auditable: every rupee credited or debited has a row explaining why.
    """
    id: str
    user_id: str
    type: TransactionType
    amount: Decimal            # signed: positive = credit, negative = debit
    status: TransactionStatus
    sale_id: Optional[str] = None
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)


@dataclass
class UserBalance:
    user_id: str
    withdrawable_balance: Decimal = Decimal("0")
    last_completed_withdrawal_at: Optional[datetime] = None
    updated_at: datetime = field(default_factory=utcnow)
