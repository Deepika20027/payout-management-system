"""
Business logic. Each class maps to one responsibility in the assignment:

    AdvancePayoutService      -> Q1, Business Rule 1 (Advance Payout)
    ReconciliationService     -> Q1, Business Rule 2 (Final Payout Calculation)
    WithdrawalService         -> Q1, Business Rule 3 (Withdrawal Restrictions)
                                  + Q2 (Failed Payout Recovery)

All money math uses Decimal. All balance mutation happens while holding the
per-user lock from UserBalanceRepository, so two concurrent calls for the
same user can't interleave and corrupt the balance.
"""

from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional

from .exceptions import (
    InsufficientBalanceError,
    InvalidAmountError,
    InvalidSaleStateError,
    InvalidTransactionStateError,
    WithdrawalTooSoonError,
)
from .models import (
    PayoutTransaction,
    RECOVERABLE_STATUSES,
    Sale,
    SaleStatus,
    TransactionStatus,
    TransactionType,
    UserBalance,
    new_id,
    utcnow,
)
from .repositories import (
    PayoutTransactionRepository,
    SaleRepository,
    UserBalanceRepository,
)

ADVANCE_PAYOUT_RATE = Decimal("0.10")
WITHDRAWAL_COOLDOWN = timedelta(hours=24)
CENT = Decimal("0.01")


def money(value) -> Decimal:
    """Normalize any numeric input to a 2-decimal-place Decimal (paise-safe)."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _credit(balance: UserBalance, amount: Decimal) -> None:
    balance.withdrawable_balance = money(balance.withdrawable_balance + amount)
    balance.updated_at = utcnow()


class AdvancePayoutService:
    """Business Rule 1: Advance Payout."""

    def __init__(self, sales: SaleRepository, balances: UserBalanceRepository,
                 transactions: PayoutTransactionRepository):
        self.sales = sales
        self.balances = balances
        self.transactions = transactions

    def run_for_sale(self, sale: Sale) -> Optional[PayoutTransaction]:
        # Re-check eligibility right before mutating -- this is what makes
        # the job safe to run concurrently / multiple times. Even if the
        # caller already filtered eligible sales, another thread may have
        # advanced this exact sale in the meantime.
        if not sale.is_advance_eligible:
            return None

        advance_amount = money(sale.earning * ADVANCE_PAYOUT_RATE)

        lock = self.balances.lock_for(sale.user_id)
        with lock:
            # Re-check under the lock: two threads could both pass the
            # `is_advance_eligible` check above before either acquires the
            # lock. This is the actual guarantee against a double advance.
            if not sale.is_advance_eligible:
                return None

            sale.advance_paid = advance_amount
            sale.advance_paid_at = utcnow()

            balance = self.balances.get(sale.user_id)
            _credit(balance, advance_amount)
            self.balances.save(balance)

            txn = PayoutTransaction(
                id=new_id("txn"),
                user_id=sale.user_id,
                type=TransactionType.ADVANCE,
                amount=advance_amount,
                status=TransactionStatus.COMPLETED,
                sale_id=sale.id,
            )
            self.transactions.add(txn)
            return txn

    def run_batch(self, user_id: Optional[str] = None) -> List[PayoutTransaction]:
        """The nightly/periodic job. Safe to trigger repeatedly (idempotent)."""
        eligible = self.sales.list_advance_eligible(user_id=user_id)
        results = []
        for sale in eligible:
            txn = self.run_for_sale(sale)
            if txn:
                results.append(txn)
        return results


class ReconciliationService:
    """Business Rule 2: Final Payout Calculation."""

    def __init__(self, sales: SaleRepository, balances: UserBalanceRepository,
                 transactions: PayoutTransactionRepository):
        self.sales = sales
        self.balances = balances
        self.transactions = transactions

    def reconcile(self, sale_id: str, new_status: SaleStatus) -> PayoutTransaction:
        if new_status not in (SaleStatus.APPROVED, SaleStatus.REJECTED):
            raise InvalidSaleStateError(
                f"A sale can only be reconciled to approved/rejected, got {new_status}"
            )

        sale = self.sales.get(sale_id)
        if sale.status != SaleStatus.PENDING:
            # Guards double-reconciliation -- an admin re-submitting the
            # same reconciliation job/form must not double-adjust payouts.
            raise InvalidSaleStateError(
                f"Sale {sale_id} is already {sale.status.value}, cannot reconcile again."
            )

        if new_status == SaleStatus.APPROVED:
            adjustment = money(sale.earning - sale.advance_paid)
        else:  # REJECTED
            adjustment = money(-sale.advance_paid)

        lock = self.balances.lock_for(sale.user_id)
        with lock:
            sale.status = new_status
            sale.reconciled_at = utcnow()

            balance = self.balances.get(sale.user_id)
            _credit(balance, adjustment)  # adjustment is already signed
            self.balances.save(balance)

            txn = PayoutTransaction(
                id=new_id("txn"),
                user_id=sale.user_id,
                type=TransactionType.FINAL_ADJUSTMENT,
                amount=adjustment,
                status=TransactionStatus.COMPLETED,
                sale_id=sale.id,
            )
            self.transactions.add(txn)
            return txn


class WithdrawalService:
    """Business Rule 3 (withdrawal restriction) + Q2 (failed payout recovery)."""

    def __init__(self, balances: UserBalanceRepository,
                 transactions: PayoutTransactionRepository):
        self.balances = balances
        self.transactions = transactions

    def request_withdrawal(self, user_id: str, amount: Optional[Decimal] = None
                            ) -> PayoutTransaction:
        """Initiate a withdrawal. Defaults to withdrawing the full available
        balance if `amount` isn't given.

        The 24h cooldown is measured from the last *COMPLETED* withdrawal
        only (see WithdrawalRecoveryService below for why) -- a withdrawal
        that later failed never counts against the user.
        """
        lock = self.balances.lock_for(user_id)
        with lock:
            balance = self.balances.get(user_id)

            last = balance.last_completed_withdrawal_at
            if last is not None:
                elapsed = utcnow() - last
                if elapsed < WITHDRAWAL_COOLDOWN:
                    remaining = (WITHDRAWAL_COOLDOWN - elapsed).total_seconds()
                    raise WithdrawalTooSoonError(remaining)

            withdraw_amount = money(amount) if amount is not None else balance.withdrawable_balance

            if withdraw_amount <= 0:
                raise InvalidAmountError("Withdrawal amount must be positive.")
            if withdraw_amount > balance.withdrawable_balance:
                raise InsufficientBalanceError(withdraw_amount, balance.withdrawable_balance)

            # Reserve the funds immediately so the same money can't be
            # withdrawn twice while this transaction is in flight.
            _credit(balance, -withdraw_amount)
            self.balances.save(balance)

            txn = PayoutTransaction(
                id=new_id("txn"),
                user_id=user_id,
                type=TransactionType.WITHDRAWAL,
                amount=-withdraw_amount,
                status=TransactionStatus.INITIATED,
            )
            self.transactions.add(txn)
            return txn

    def update_withdrawal_status(self, txn_id: str,
                                  new_status: TransactionStatus) -> PayoutTransaction:
        """Q2: Failed Payout Recovery.

        Called by whatever confirms the outcome of a withdrawal (a payment
        gateway webhook, a bank-transfer status poll, an admin action).
        """
        txn = self.transactions.get(txn_id)

        if txn.type != TransactionType.WITHDRAWAL:
            raise InvalidTransactionStateError("Only WITHDRAWAL transactions have a recovery flow.")
        if txn.status != TransactionStatus.INITIATED:
            raise InvalidTransactionStateError(
                f"Transaction {txn_id} already resolved as {txn.status.value}."
            )

        lock = self.balances.lock_for(txn.user_id)
        with lock:
            balance = self.balances.get(txn.user_id)

            if new_status == TransactionStatus.COMPLETED:
                # Money left the system successfully. Start the 24h clock.
                balance.last_completed_withdrawal_at = utcnow()

            elif new_status in RECOVERABLE_STATUSES:
                # Cancelled / Rejected / Failed -> credit the reserved
                # amount back so the user can withdraw it again. Because
                # last_completed_withdrawal_at is untouched, no cooldown
                # was ever started by this attempt -- the user can retry
                # immediately.
                _credit(balance, -txn.amount)  # txn.amount is negative; this adds it back
            else:
                raise InvalidTransactionStateError(f"Unsupported status {new_status}")

            balance.updated_at = utcnow()
            self.balances.save(balance)

            txn.status = new_status
            txn.updated_at = utcnow()
            return txn
