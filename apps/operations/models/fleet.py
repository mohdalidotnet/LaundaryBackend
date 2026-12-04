from django.db import models


class Driver(models.Model):
    driver_id = models.BigAutoField(primary_key=True)
    inst = models.ForeignKey("administration.Institution", models.DO_NOTHING, db_column="inst_id",
                             db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    driver_name = models.TextField()
    driver_mob = models.TextField()
    driver_email = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    details = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "laundary_drivers"
        ordering = ["driver_name"]

    def __str__(self):
        return self.driver_name


class Vehicle(models.Model):
    vehicle_id = models.BigAutoField(primary_key=True)
    vehicle_name = models.TextField()
    vehicle_no = models.TextField()
    model_no = models.TextField(blank=True, null=True)
    reg_renewal = models.DateField(blank=True, null=True)
    insur_expiry = models.DateField(blank=True, null=True)
    active = models.BooleanField(default=True)
    inst = models.ForeignKey("administration.Institution", models.DO_NOTHING, db_column="inst_id",
                             db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    rfid = models.TextField(blank=True, null=True)
    rfcode = models.TextField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "laundary_vehile"
        ordering = ["vehicle_name"]

    def __str__(self):
        return f"{self.vehicle_name} ({self.vehicle_no})"
