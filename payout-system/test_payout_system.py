"""
Test suite. Run with: python -m pytest test_payout_system.py -v
(or: python -m unittest test_payout_system.py -v)
"""

import unittest
from decimal import Decimal

from api import PayoutAPI
from src.exceptions import (
    InsufficientBalanceError,
    InvalidSaleStateError,
    WithdrawalTooSoonError,
)


class TestAdvancePayout(unittest.TestCase):
    def test_advance_is_ten_percent(self):
        api = PayoutAPI()
        sale = api.create_sale("u1", "brand_1", 30)
        api.run_advance_payout_job()
        sale = api.sales_repo.get(sale.id)
        self.assertEqual(sale.advance_paid, Decimal("3.00"))
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("3.00"))

    def test_running_job_twice_does_not_double_pay(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 30)
        api.run_advance_payout_job()
        api.run_advance_payout_job()
        api.run_advance_payout_job()
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("3.00"))

    def test_reconciled_sale_is_not_advance_eligible(self):
        api = PayoutAPI()
        sale = api.create_sale("u1", "brand_1", 30)
        api.reconcile_sale(sale.id, "approved")
        # No advance was ever paid because it got reconciled first.
        api.run_advance_payout_job()
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("30.00"))


class TestReconciliation(unittest.TestCase):
    def test_approved_case_from_pdf(self):
        api = PayoutAPI()
        sale = api.create_sale("u1", "brand_1", 30)
        api.run_advance_payout_job()  # advance = 3
        txn = api.reconcile_sale(sale.id, "approved")
        self.assertEqual(txn.amount, Decimal("27.00"))
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("30.00"))

    def test_rejected_case_from_pdf(self):
        api = PayoutAPI()
        sale = api.create_sale("u1", "brand_1", 50)
        api.run_advance_payout_job()  # advance = 5
        txn = api.reconcile_sale(sale.id, "rejected")
        self.assertEqual(txn.amount, Decimal("-5.00"))
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("0.00"))

    def test_cannot_reconcile_twice(self):
        api = PayoutAPI()
        sale = api.create_sale("u1", "brand_1", 50)
        api.reconcile_sale(sale.id, "approved")
        with self.assertRaises(InvalidSaleStateError):
            api.reconcile_sale(sale.id, "rejected")

    def test_full_worked_example_from_pdf(self):
        """3 sales of ₹40 each; 1 rejected, 2 approved.

        PDF says: Total Final Payout (sum of reconciliation adjustments)
        = -4 + 36 + 36 = ₹68. That's on top of the ₹12 advance already
        paid out earlier, so the cumulative balance is ₹80 -- exactly the
        earnings of the 2 approved sales, since the rejected sale nets
        to ₹0 (₹4 advance - ₹4 clawback).
        """
        api = PayoutAPI()
        sales = [api.create_sale("john_doe", "brand_1", 40) for _ in range(3)]
        api.run_advance_payout_job()
        self.assertEqual(api.get_balance("john_doe").withdrawable_balance, Decimal("12.00"))

        adjustments = []
        for sale, outcome in zip(sales, ["rejected", "approved", "approved"]):
            txn = api.reconcile_sale(sale.id, outcome)
            adjustments.append(txn.amount)

        self.assertEqual(sum(adjustments), Decimal("68.00"))  # matches PDF's "Total Final Payout"
        self.assertEqual(api.get_balance("john_doe").withdrawable_balance, Decimal("80.00"))


class TestWithdrawalRestriction(unittest.TestCase):
    def test_second_withdrawal_blocked_within_24h_of_a_completed_one(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 100)
        api.run_advance_payout_job()
        api.reconcile_sale(api.list_sales("u1")[0].id, "approved")

        txn = api.request_withdrawal("u1", Decimal("50"))
        api.update_withdrawal_status(txn.id, "COMPLETED")

        with self.assertRaises(WithdrawalTooSoonError):
            api.request_withdrawal("u1", Decimal("10"))

    def test_cannot_withdraw_more_than_balance(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 10)
        api.run_advance_payout_job()
        with self.assertRaises(InsufficientBalanceError):
            api.request_withdrawal("u1", Decimal("999"))


class TestFailedPayoutRecovery(unittest.TestCase):
    def test_failed_withdrawal_is_credited_back(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 100)
        api.run_advance_payout_job()  # balance = 10
        txn = api.request_withdrawal("u1", Decimal("10"))
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("0.00"))

        api.update_withdrawal_status(txn.id, "FAILED")
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("10.00"))

    def test_failed_withdrawal_does_not_start_cooldown(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 100)
        api.run_advance_payout_job()  # balance = 10

        txn = api.request_withdrawal("u1", Decimal("10"))
        api.update_withdrawal_status(txn.id, "CANCELLED")

        # Should succeed immediately -- no 24h wait was ever triggered.
        txn2 = api.request_withdrawal("u1", Decimal("10"))
        self.assertIsNotNone(txn2)

    def test_rejected_withdrawal_recovered_same_as_failed(self):
        api = PayoutAPI()
        api.create_sale("u1", "brand_1", 100)
        api.run_advance_payout_job()
        txn = api.request_withdrawal("u1", Decimal("10"))
        api.update_withdrawal_status(txn.id, "REJECTED")
        self.assertEqual(api.get_balance("u1").withdrawable_balance, Decimal("10.00"))


if __name__ == "__main__":
    unittest.main()
