"""
API layer.

This is written as plain Python functions with an `@endpoint` mapping so the
same logic can be dropped into Flask / FastAPI / Django in about 10 minutes
(just decorate each function with the framework's router). Keeping the HTTP
framework out of the assignment keeps the reviewer's setup to `python demo.py`
with zero pip installs.

    POST   /sales                              -> create_sale
    POST   /admin/sales/{sale_id}/reconcile     -> reconcile_sale
    POST   /jobs/advance-payout                 -> run_advance_payout_job
    POST   /users/{user_id}/withdrawals         -> request_withdrawal
    POST   /withdrawals/{txn_id}/status         -> update_withdrawal_status
    GET    /users/{user_id}/balance             -> get_balance
    GET    /users/{user_id}/sales               -> list_sales
    GET    /users/{user_id}/transactions        -> list_transactions
"""

from decimal import Decimal
from typing import Optional

from src.exceptions import PayoutSystemError
from src.models import Sale, SaleStatus, new_id
from src.repositories import PayoutTransactionRepository, SaleRepository, UserBalanceRepository
from src.services import AdvancePayoutService, ReconciliationService, WithdrawalService, money


class PayoutAPI:
    """Wires the repositories + services together and exposes one method per endpoint."""

    def __init__(self):
        self.sales_repo = SaleRepository()
        self.balances_repo = UserBalanceRepository()
        self.transactions_repo = PayoutTransactionRepository()

        self.advance_service = AdvancePayoutService(
            self.sales_repo, self.balances_repo, self.transactions_repo)
        self.reconciliation_service = ReconciliationService(
            self.sales_repo, self.balances_repo, self.transactions_repo)
        self.withdrawal_service = WithdrawalService(
            self.balances_repo, self.transactions_repo)

    # -- POST /sales --------------------------------------------------
    def create_sale(self, user_id: str, brand: str, earning) -> Sale:
        sale = Sale(id=new_id("sale"), user_id=user_id, brand=brand, earning=money(earning))
        return self.sales_repo.add(sale)

    # -- POST /jobs/advance-payout --------------------------------------
    def run_advance_payout_job(self, user_id: Optional[str] = None):
        return self.advance_service.run_batch(user_id=user_id)

    # -- POST /admin/sales/{sale_id}/reconcile ---------------------------
    def reconcile_sale(self, sale_id: str, new_status: str):
        return self.reconciliation_service.reconcile(sale_id, SaleStatus(new_status))

    # -- POST /users/{user_id}/withdrawals -------------------------------
    def request_withdrawal(self, user_id: str, amount: Optional[Decimal] = None):
        return self.withdrawal_service.request_withdrawal(user_id, amount)

    # -- POST /withdrawals/{txn_id}/status -------------------------------
    def update_withdrawal_status(self, txn_id: str, new_status: str):
        from src.models import TransactionStatus
        return self.withdrawal_service.update_withdrawal_status(txn_id, TransactionStatus(new_status))

    # -- GET /users/{user_id}/balance -------------------------------------
    def get_balance(self, user_id: str):
        return self.balances_repo.get(user_id)

    # -- GET /users/{user_id}/sales -----------------------------------------
    def list_sales(self, user_id: str):
        return self.sales_repo.list_by_user(user_id)

    # -- GET /users/{user_id}/transactions ------------------------------------
    def list_transactions(self, user_id: str):
        return self.transactions_repo.list_by_user(user_id)
