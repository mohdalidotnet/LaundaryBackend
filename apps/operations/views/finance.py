from django.db import transaction
from django.utils import timezone

from apps.common.permissions import registered_screen
from apps.common.viewsets import ScopedModelViewSet

from .. import serializers as s
from ..models import DailyExpense, DailyPayment, DailyReceipt
from ..services import numbering


class CashBookViewSet(ScopedModelViewSet):
    """Expense / payment / receipt entries. Rights come from the entries sub-screens under Accounts
    (/accounts/expenses, /accounts/payments, /accounts/receipts), or /accounts until add_account_entries has run."""

    entry_screen = None
    inst_field = "inst_id"
    filter_columns = ["tran_type", "active"]

    @property
    def screen_path(self):
        return registered_screen(self.entry_screen, "/accounts")

    def number_for(self, instance):
        raise NotImplementedError

    @transaction.atomic
    def perform_create(self, serializer):
        values = self.scope_values()
        values.update(created_by=self.request.user.user_id, created_at=timezone.now(),
                      business_date=timezone.localdate(), **{self.number_field: f"TMP-{timezone.now().timestamp()}"})
        instance = serializer.save(**values)
        setattr(instance, self.number_field, self.number_for(instance))
        instance.save(update_fields=[self.number_field])
        self.audit("CREATE", instance, instance.amount)

    def perform_update(self, serializer):
        instance = serializer.save()
        self.audit("UPDATE", instance, instance.amount)


class DailyExpenseViewSet(CashBookViewSet):
    queryset = DailyExpense.objects.select_related("expense_head", "inst")
    serializer_class = s.DailyExpenseSerializer
    audit_entity = "expense"
    entry_screen = "/accounts/expenses"
    number_field = "voucher_no"
    search_fields = ["voucher_no", "receipt_no", "expense_narration", "tran_reference", "expense_head__expense_desc"]
    filter_columns = ["expense_head_id", "tran_type", "active"]
    date_range_columns = ["expense_date"]
    ordering_fields = ["expense_id", "expense_date", "amount"]

    def number_for(self, instance):
        return numbering.expense_voucher(instance.expense_id)


class DailyPaymentViewSet(CashBookViewSet):
    queryset = DailyPayment.objects.select_related("payment_head", "inst")
    serializer_class = s.DailyPaymentSerializer
    audit_entity = "payment"
    entry_screen = "/accounts/payments"
    number_field = "voucher_no"
    search_fields = ["voucher_no", "receipt_no", "payment_narration", "tran_reference", "payment_head__payment_desc"]
    filter_columns = ["payment_head_id", "tran_type", "active"]
    date_range_columns = ["payment_date"]
    ordering_fields = ["payment_id", "payment_date", "amount"]

    def number_for(self, instance):
        return numbering.timestamp_voucher("PY")


class DailyReceiptViewSet(CashBookViewSet):
    queryset = DailyReceipt.objects.select_related("receipt_head", "inst")
    serializer_class = s.DailyReceiptSerializer
    audit_entity = "receipt"
    entry_screen = "/accounts/receipts"
    number_field = "receipt_no"
    search_fields = ["receipt_no", "voucher_no", "receipt_narration", "tran_reference", "receipt_head__receipt_desc"]
    filter_columns = ["receipt_head_id", "tran_type", "active"]
    date_range_columns = ["receipt_date"]
    ordering_fields = ["rec_id", "receipt_date", "amount"]

    def number_for(self, instance):
        return numbering.daily_receipt_no(instance.rec_id)
