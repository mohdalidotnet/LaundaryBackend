from django.db import models
from django.utils import timezone

INST = "administration.Institution"


class DailyExpense(models.Model):
    expense_id = models.BigAutoField(primary_key=True)
    expense_head = models.ForeignKey("administration.ExpenseHead", models.RESTRICT, db_column="expense_head_id",
                                     related_name="expenses")
    expense_narration = models.TextField(blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    tran_type = models.TextField()
    tran_reference = models.TextField(blank=True, null=True)
    voucher_no = models.TextField()
    receipt_no = models.TextField(blank=True, null=True)   # supplier bill / receipt number, typed by the user
    expense_date = models.DateField()
    business_date = models.DateField()
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "daily_expense"
        ordering = ["-expense_id"]


class DailyPayment(models.Model):
    payment_id = models.BigAutoField(primary_key=True)
    payment_head = models.ForeignKey("administration.PaymentHead", models.RESTRICT, db_column="payment_head_id",
                                     related_name="payments")
    payment_narration = models.TextField(blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    tran_type = models.TextField()
    tran_reference = models.TextField(blank=True, null=True)
    voucher_no = models.TextField()
    receipt_no = models.TextField(blank=True, null=True)   # payee's bill / receipt number, typed by the user
    payment_date = models.DateField()
    business_date = models.DateField()
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "daily_payments"
        ordering = ["-payment_id"]


class DailyReceipt(models.Model):
    rec_id = models.BigAutoField(primary_key=True)
    receipt_head = models.ForeignKey("administration.ReceiptHead", models.RESTRICT, db_column="receipt_head_id",
                                     related_name="receipts")
    receipt_narration = models.TextField(blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    tran_type = models.TextField()
    tran_reference = models.TextField(blank=True, null=True)
    receipt_no = models.TextField()
    voucher_no = models.TextField(blank=True, null=True)   # payer's voucher / reference number, typed by the user
    receipt_date = models.DateField()
    business_date = models.DateField()
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "daily_receipts"
        ordering = ["-rec_id"]
