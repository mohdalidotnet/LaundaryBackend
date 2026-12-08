"""Credit invoices and house-driver commissions (tables made by `manage.py add_counter_features`)."""
from django.db import models
from django.utils import timezone

INST = "administration.Institution"


class CustomerInvoice(models.Model):
    """act_customer_invoices – an order sold on credit. Paid / balance follow the order's payments."""

    invoice_id = models.BigAutoField(primary_key=True)
    invoice_no = models.TextField(unique=True)
    customer = models.ForeignKey("customers.Customer", models.RESTRICT, db_column="customer_id",
                                 related_name="invoices")
    order = models.OneToOneField("operations.Order", models.RESTRICT, db_column="order_id", related_name="invoice")
    invoice_date = models.DateField()
    due_date = models.DateField(blank=True, null=True)
    invoice_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.TextField(default="OPEN")
    notes = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "act_customer_invoices"
        ordering = ["invoice_date", "invoice_id"]


class DriverCommission(models.Model):
    """act_driver_commissions – commission given to a house-driver customer for their orders
    from_order_id … upto_order_id (the next commission starts after upto_order_id)."""

    commission_id = models.BigAutoField(primary_key=True)
    voucher_no = models.TextField(unique=True)
    customer = models.ForeignKey("customers.Customer", models.RESTRICT, db_column="customer_id",
                                 related_name="commissions")
    from_order_id = models.BigIntegerField()
    upto_order_id = models.BigIntegerField()
    order_count = models.IntegerField()
    order_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, blank=True, null=True)
    commission_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_date = models.DateField()
    tran_type = models.TextField(default="CASH")
    tran_ref = models.TextField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "act_driver_commissions"
        ordering = ["-commission_id"]
