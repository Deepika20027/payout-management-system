"""
Repository layer: the only place that touches "storage".

Implemented in-memory (plain dicts + a per-user lock) so the assignment is
runnable with zero setup. Every method signature is written the way it would
be if it were backed by SQL (schema.sql mirrors these exact tables), so
swapping the internals for `psycopg2`/`SQLAlchemy` later would not require
changing a single line in services.py -- only in this file.
"""

import threading
from typing import Dict, List, Optional

from .exceptions import SaleNotFoundError, TransactionNotFoundError, UserNotFoundError
from .models import PayoutTransaction, Sale, UserBalance


class SaleRepository:
    def __init__(self):
        self._sales: Dict[str, Sale] = {}

    def add(self, sale: Sale) -> Sale:
        self._sales[sale.id] = sale
        return sale

    def get(self, sale_id: str) -> Sale:
        try:
            return self._sales[sale_id]
        except KeyError:
            raise SaleNotFoundError(sale_id)

    def list_by_user(self, user_id: str) -> List[Sale]:
        return [s for s in self._sales.values() if s.user_id == user_id]

    def list_advance_eligible(self, user_id: Optional[str] = None) -> List[Sale]:
        """Pending sales that have never received an advance payout.

        In a real DB this would be:
            SELECT * FROM sales
            WHERE status = 'pending' AND advance_paid_at IS NULL
            [AND user_id = :user_id]
        An index on (status, advance_paid_at) keeps this cheap even with a
        huge sales table, since the batch job runs frequently.
        """
        sales = [s for s in self._sales.values() if s.is_advance_eligible]
        if user_id is not None:
            sales = [s for s in sales if s.user_id == user_id]
        return sales


class PayoutTransactionRepository:
    def __init__(self):
        self._transactions: Dict[str, PayoutTransaction] = {}

    def add(self, txn: PayoutTransaction) -> PayoutTransaction:
        self._transactions[txn.id] = txn
        return txn

    def get(self, txn_id: str) -> PayoutTransaction:
        try:
            return self._transactions[txn_id]
        except KeyError:
            raise TransactionNotFoundError(txn_id)

    def list_by_user(self, user_id: str) -> List[PayoutTransaction]:
        return [t for t in self._transactions.values() if t.user_id == user_id]


class UserBalanceRepository:
    def __init__(self):
        self._balances: Dict[str, UserBalance] = {}
        # One lock per user id: two concurrent requests for the SAME user
        # (e.g. two withdrawal clicks, or a withdrawal racing the advance
        # job) are serialized; different users never block each other.
        self._locks: Dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _get_or_create(self, user_id: str) -> UserBalance:
        if user_id not in self._balances:
            self._balances[user_id] = UserBalance(user_id=user_id)
        return self._balances[user_id]

    def get(self, user_id: str) -> UserBalance:
        return self._get_or_create(user_id)

    def lock_for(self, user_id: str) -> threading.Lock:
        with self._locks_guard:
            if user_id not in self._locks:
                self._locks[user_id] = threading.Lock()
            return self._locks[user_id]

    def save(self, balance: UserBalance) -> UserBalance:
        self._balances[balance.user_id] = balance
        return balance
