from decimal import Decimal

from django.test import SimpleTestCase

from apps.common.constants import OrderStatus

from .services import numbering
from .services.pricing import payment_status, price_line


class PricingTests(SimpleTestCase):
    def test_matches_existing_order_line(self):
        # custom_orders_details row 1: 4 shirts x 40, +25 % service, 5 % tax -> 160 / 40 / 10 / 210
        line = price_line(4, 40, extra_percent=25, reduction_percent=0, tax_percent=5)
        self.assertEqual((line.line_base, line.service_adjustment, line.tax_amount, line.cost),
                         (Decimal("160.00"), Decimal("40.00"), Decimal("10.00"), Decimal("210.00")))

    def test_dry_clean_line(self):
        line = price_line(1, 2, tax_percent=5)  # row 7: 2.00 + 0.10 tax = 2.10
        self.assertEqual(line.cost, Decimal("2.10"))

    def test_reduction(self):
        self.assertEqual(price_line(2, 50, reduction_percent=10).cost, Decimal("90.00"))

    def test_payment_status(self):
        self.assertEqual(payment_status(Decimal(100), Decimal(0)), "UNPAID")
        self.assertEqual(payment_status(Decimal(100), Decimal(50)), "PARTIAL")
        self.assertEqual(payment_status(Decimal(100), Decimal(100)), "PAID")


class NumberingTests(SimpleTestCase):
    def test_formats(self):
        self.assertEqual(numbering.order_no("BF", 1, 5), "BF1-00005")
        self.assertEqual(numbering.tag_code(5), "T0005")
        self.assertEqual(numbering.receipt_no(4), "RC00004")
        self.assertEqual(numbering.expense_voucher(1), "EX00001")


class StatusFlowTests(SimpleTestCase):
    def test_positions(self):
        self.assertLess(OrderStatus.position("RECEIVED"), OrderStatus.position("WASHING"))
        self.assertLess(OrderStatus.position("READY_TO_DELIVER"), OrderStatus.position("PAYMENTS_DONE"))


class DeliveryNeedsCollectionTests(SimpleTestCase):
    """An order is delivered only after its balance is collected (Cash/Card/Farwan/Cheque) or put on Credit."""

    def _order(self, balance):
        from types import SimpleNamespace
        return SimpleNamespace(pk=1, balance=Decimal(balance), order_no="ORD00001")

    def _check(self, balance, on_credit):
        from unittest import mock

        from apps.common.exceptions import BusinessRuleError
        from apps.operations.services import orders
        with mock.patch.object(orders.CustomerInvoice, "objects") as inv:
            inv.filter.return_value.exists.return_value = on_credit
            try:
                orders.ensure_collected(self._order(balance))
                return True
            except BusinessRuleError:
                return False

    def test_paid_order_can_be_delivered(self):
        self.assertTrue(self._check("0.00", on_credit=False))

    def test_unpaid_order_is_blocked(self):
        self.assertFalse(self._check("12.50", on_credit=False))

    def test_order_put_on_credit_can_be_delivered(self):
        self.assertTrue(self._check("12.50", on_credit=True))
