"""Customers, pickup bookings and booking history (managed=False)."""
from django.db import models
from django.utils import timezone


class Customer(models.Model):
    customer_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField()
    default_inst = models.ForeignKey("administration.Institution", models.DO_NOTHING, db_column="default_inst_id",
                                     db_constraint=False, blank=True, null=True, related_name="+")
    user_id = models.BigIntegerField(blank=True, null=True)
    customer_name = models.TextField()
    email = models.TextField(blank=True, null=True)
    mobile = models.TextField()
    whatsapp_no = models.TextField(blank=True, null=True)
    building_no = models.TextField(blank=True, null=True)
    landmark = models.TextField(blank=True, null=True)
    street = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    pobox = models.TextField(blank=True, null=True)
    # map pin of the customer's address (added by `manage.py add_customer_location`)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    # added by `manage.py add_counter_features`
    customer_nature = models.TextField(default="NORMAL")   # NORMAL / HOUSE_DRIVER
    zone = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_by = models.BigIntegerField(blank=True, null=True)
    updated_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "admn_customers"
        ordering = ["-customer_id"]

    def __str__(self):
        return self.customer_name


class Booking(models.Model):
    booking_id = models.BigAutoField(primary_key=True)
    customer = models.ForeignKey(Customer, models.RESTRICT, db_column="customer_id", related_name="bookings")
    landmark = models.TextField(blank=True, null=True)
    pickup_address = models.TextField(blank=True, null=True)   # "Building …, Street …, Zone …" (kept for reports)
    # structured pickup address (added by `manage.py add_counter_features`)
    building_no = models.TextField(blank=True, null=True)
    street = models.TextField(blank=True, null=True)
    zone = models.TextField(blank=True, null=True)
    booking_date = models.DateField()
    booking_time = models.TimeField()
    status = models.TextField(default="REQUESTED")
    collected_by = models.BigIntegerField(blank=True, null=True)
    collected_date = models.DateTimeField(blank=True, null=True)
    active = models.BooleanField(default=True)
    tenant_id = models.BigIntegerField()
    inst = models.ForeignKey("administration.Institution", models.DO_NOTHING, db_column="inst_id",
                             db_constraint=False, related_name="+")
    customer_notes = models.TextField(blank=True, null=True)
    assigned_driver = models.ForeignKey("operations.Driver", models.DO_NOTHING, db_column="assigned_driver_id",
                                        db_constraint=False, blank=True, null=True, related_name="+")
    assigned_vehicle = models.ForeignKey("operations.Vehicle", models.DO_NOTHING, db_column="assigned_vehicle_id",
                                         db_constraint=False, blank=True, null=True, related_name="+")
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(blank=True, null=True)
    assigned_date = models.DateField(blank=True, null=True)
    assigned_time = models.TimeField(blank=True, null=True)
    collected_on = models.DateField(blank=True, null=True)
    collected_time = models.TimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "customer_booking"
        ordering = ["-booking_id"]


class BookingStatusHistory(models.Model):
    history_id = models.BigAutoField(primary_key=True)
    booking = models.ForeignKey(Booking, models.DO_NOTHING, db_column="booking_id", db_constraint=False,
                                related_name="history")
    status = models.TextField()
    changed_by = models.BigIntegerField()
    changed_at = models.DateTimeField(default=timezone.now)
    note = models.TextField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "booking_status_history"
        ordering = ["history_id"]
