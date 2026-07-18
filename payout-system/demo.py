"""
Runnable demo that reproduces the exact worked example from the assignment
PDF, plus a walkthrough of the withdrawal restriction and failed-payout
recovery flow (Question 2).

Run: python demo.py
"""

from decimal import Decimal

from api import PayoutAPI
from src.exceptions import WithdrawalTooSoonError, InsufficientBalanceError
from src.models import TransactionStatus


def section(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def main():
    api = PayoutAPI()
    user = "john_doe"

    # ------------------------------------------------------------------
    section("STEP 1 — Three pending sales come in (₹40 earning each)")
    for _ in range(3):
        sale = api.create_sale(user_id=user, brand="brand_1", earning=40)
        print(f"  created {sale.id}: earning=₹{sale.earning} status={sale.status.value}")

    section("STEP 2 — Advance payout job runs (10% of each pending sale)")
    advances = api.run_advance_payout_job()
    for txn in advances:
        print(f"  {txn.id}: sale={txn.sale_id} credited ₹{txn.amount}")
    balance = api.get_balance(user)
    print(f"  -> balance after advances: ₹{balance.withdrawable_balance}  (expected ₹12.00)")

    section("STEP 2b — Running the SAME job again must NOT double-pay")
    advances_again = api.run_advance_payout_job()
    print(f"  transactions created on 2nd run: {len(advances_again)}  (expected 0)")

    section("STEP 3 — Reconciliation: 1 rejected, 2 approved")
    sales = api.list_sales(user)
    outcomes = ["rejected", "approved", "approved"]
    total_adjustment = Decimal("0")
    for sale, outcome in zip(sales, outcomes):
        txn = api.reconcile_sale(sale.id, outcome)
        total_adjustment += txn.amount
        print(f"  {sale.id} -> {outcome}: adjustment ₹{txn.amount}")

    print(f"\n  -> Sum of reconciliation adjustments: ₹{total_adjustment}  "
          f"(expected ₹68.00 — matches the PDF's 'Total Final Payout')")

    balance = api.get_balance(user)
    print(f"  -> Cumulative balance (advance ₹12 already paid + ₹{total_adjustment} adjustment): "
          f"₹{balance.withdrawable_balance}  (expected ₹80.00 = the 2 approved sales' full earnings, "
          f"since the rejected sale nets out to ₹0)")

    # ------------------------------------------------------------------
    section("QUESTION 2 — Withdrawal restriction (1 per 24h) & failed payout recovery")

    print(f"Available balance: ₹{balance.withdrawable_balance}")
    txn = api.request_withdrawal(user, amount=Decimal("20"))
    print(f"  Withdrawal requested: {txn.id} amount=₹{-txn.amount} status={txn.status.value}")
    print(f"  Balance immediately reserved: ₹{api.get_balance(user).withdrawable_balance}")

    # Simulate the payment gateway reporting this withdrawal FAILED.
    print(f"\nGateway reports withdrawal {txn.id} as FAILED...")
    api.update_withdrawal_status(txn.id, "FAILED")
    print(f"  Balance credited back: ₹{api.get_balance(user).withdrawable_balance}  "
          f"(expected ₹80.00 — the ₹20 came back)")

    print("\nBecause that withdrawal failed, the user can retry IMMEDIATELY "
          "(no 24h wait was ever started):")
    txn2 = api.request_withdrawal(user, amount=Decimal("20"))
    print(f"  New withdrawal accepted: {txn2.id} status={txn2.status.value}")

    print(f"\nThis time the gateway reports it COMPLETED:")
    api.update_withdrawal_status(txn2.id, "COMPLETED")
    print(f"  Balance now: ₹{api.get_balance(user).withdrawable_balance}  (expected ₹48.00)")

    print("\nNow the 24h cooldown IS active. A second withdrawal attempt right now:")
    try:
        api.request_withdrawal(user, amount=Decimal("10"))
    except WithdrawalTooSoonError as e:
        print(f"  Blocked as expected: {e}")

    print("\nTrying to withdraw more than the available balance (fresh user, no cooldown active):")
    other_sale = api.create_sale("jane_doe", "brand_2", 10)
    api.run_advance_payout_job(user_id="jane_doe")
    try:
        api.request_withdrawal("jane_doe", amount=Decimal("999"))
    except InsufficientBalanceError as e:
        print(f"  Blocked as expected: {e}")


if __name__ == "__main__":
    main()
