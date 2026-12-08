from django.db import models
from django.utils import timezone

INST = "administration.Institution"


class Order(models.Model):
    order_id = models.BigAutoField(primary_key=True)
    order_no = models.TextField(unique=True)
    tag_code = models.TextField()
    customer = models.ForeignKey("customers.Customer", models.RESTRICT, db_column="customer_id", related_name="orders")
    booking = models.ForeignKey("customers.Booking", models.RESTRICT, db_column="booking_id", blank=True, null=True,
                                related_name="orders")
    order_date = models.DateField()
    total_item = models.IntegerField(default=0)
    service_mode = models.TextField(default="WALK_IN")
    item_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    service_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_due = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    advance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_status = models.TextField(default="UNPAID")
    status = models.TextField(default="COLLECTED_TAGGED")
    delivery_on = models.DateField(blank=True, null=True)
    cancelled_reason = models.TextField(blank=True, null=True)
    cancelled_by = models.BigIntegerField(blank=True, null=True)
    idempotency_key = models.TextField(unique=True, blank=True, null=True)
    inst = models.ForeignKey(INST, models.RESTRICT, db_column="inst_id", related_name="orders")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_by = models.BigIntegerField(blank=True, null=True)
    updated_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "customer_orders"
        ordering = ["-order_id"]

    def __str__(self):
        return self.order_no


class OrderDetail(models.Model):
    order_det_id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(Order, models.CASCADE, db_column="order_id", related_name="details")
    nos = models.DecimalField(max_digits=10, decimal_places=3)
    item = models.ForeignKey("operations.Item", models.DO_NOTHING, db_column="item_id", db_constraint=False,
                             related_name="+")
    service_type = models.ForeignKey("operations.ServiceType", models.DO_NOTHING, db_column="service_type_id",
                                     db_constraint=False, related_name="+")
    # item_name / service_name are not kept on the line any more (see add_counter_features): use item / service_type
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    extra_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    reduction_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    line_base = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    service_adjustment = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.TextField()
    inst_id = models.BigIntegerField()
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "custom_orders_details"
        ordering = ["order_det_id"]


class OrderStatusHistory(models.Model):
    history_id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(Order, models.DO_NOTHING, db_column="order_id", db_constraint=False,
                              related_name="history")
    status = models.TextField()
    changed_by = models.BigIntegerField()
    changed_at = models.DateTimeField(default=timezone.now)
    note = models.TextField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "order_status_history"
        ordering = ["history_id"]


class Delivery(models.Model):
    delivery_id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(Order, models.RESTRICT, db_column="order_id", related_name="deliveries")
    vehicle = models.ForeignKey("operations.Vehicle", models.DO_NOTHING, db_column="vehicle_id", db_constraint=False,
                                blank=True, null=True, related_name="+")
    driver = models.ForeignKey("operations.Driver", models.DO_NOTHING, db_column="driver_id", db_constraint=False,
                               blank=True, null=True, related_name="+")
    delivery_status = models.TextField(default="PENDING")
    delivery_by = models.BigIntegerField(blank=True, null=True)
    delivered_at = models.DateTimeField(blank=True, null=True)
    received_by_name = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, null=True)
    # when the delivery was assigned to the driver, as entered (added by `manage.py add_counter_features`)
    assigned_date = models.DateField(blank=True, null=True)
    assigned_time = models.TimeField(blank=True, null=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "custom_orders_delivery"
        ordering = ["-delivery_id"]


class DeliveryStatusHistory(models.Model):
    history_id = models.BigAutoField(primary_key=True)
    delivery = models.ForeignKey(Delivery, models.DO_NOTHING, db_column="delivery_id", db_constraint=False,
                                 related_name="history")
    status = models.TextField()
    changed_by = models.BigIntegerField()
    changed_at = models.DateTimeField(default=timezone.now)
    note = models.TextField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "delivery_status_history"
        ordering = ["history_id"]


class Collection(models.Model):
    """customer_collection – a payment received against an order."""

    collection_id = models.BigAutoField(primary_key=True)
    order = models.ForeignKey(Order, models.RESTRICT, db_column="order_id", related_name="collections")
    customer = models.ForeignKey("customers.Customer", models.DO_NOTHING, db_column="customer_id",
                                 db_constraint=False, related_name="+")
    collected_amount = models.DecimalField(max_digits=12, decimal_places=2)
    # added by `manage.py add_counter_features`: discount given with this payment. It settles part of the order
    # like the amount collected, but is not money received (cash reports use collected_amount only).
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    receipt_no = models.TextField()
    tran_type = models.TextField()
    tran_ref = models.TextField(blank=True, null=True)
    idempotency_key = models.TextField(blank=True, null=True)
    collected_date = models.DateTimeField(default=timezone.now)
    business_date = models.DateField()
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "customer_collection"
        unique_together = (("order", "idempotency_key"),)
        ordering = ["-collection_id"]
