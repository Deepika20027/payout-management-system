"""
Domain-specific exceptions.

Keeping these separate from generic Python exceptions makes the API layer's
job easy: catch PayoutSystemError -> map to an HTTP 4xx with a clean message.
Anything else that leaks through is a genuine bug -> 500.
"""


class PayoutSystemError(Exception):
    """Base class for all expected/business-rule errors in this system."""


class SaleNotFoundError(PayoutSystemError):
    pass


class UserNotFoundError(PayoutSystemError):
    pass


class TransactionNotFoundError(PayoutSystemError):
    pass


class InvalidSaleStateError(PayoutSystemError):
    """Raised when an operation expects a sale to be in a state it isn't in.

    e.g. trying to reconcile a sale that is already approved/rejected.
    """


class InvalidTransactionStateError(PayoutSystemError):
    """Raised when a transaction status transition is not allowed.

    e.g. trying to mark an already-COMPLETED withdrawal as FAILED.
    """


class WithdrawalTooSoonError(PayoutSystemError):
    """Raised when a user tries to withdraw before the 24h cooldown expires."""

    def __init__(self, retry_after_seconds: float):
        self.retry_after_seconds = retry_after_seconds
        super().__init__(
            f"Another withdrawal is allowed only after {retry_after_seconds:.0f} more seconds."
        )


class InsufficientBalanceError(PayoutSystemError):
    def __init__(self, requested, available):
        self.requested = requested
        self.available = available
        super().__init__(
            f"Requested withdrawal {requested} exceeds withdrawable balance {available}."
        )


class InvalidAmountError(PayoutSystemError):
    pass
