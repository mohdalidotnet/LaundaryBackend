from django.db import models
from django.utils import timezone

INST = "administration.Institution"
UNIT = "administration.Unit"


class Material(models.Model):
    material_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField()
    material_name = models.TextField()
    local_name = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "laundry_materials"
        ordering = ["material_name"]

    def __str__(self):
        return self.material_name


class Supplier(models.Model):
    supplier_id = models.BigAutoField(primary_key=True)
    supplier_name = models.TextField()
    contact_person = models.TextField(blank=True, null=True)
    mobile = models.TextField(blank=True, null=True)
    email = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    tax_no = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    tenant_id = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "suppliers"
        ordering = ["supplier_name"]

    def __str__(self):
        return self.supplier_name


class Purchase(models.Model):
    purchase_id = models.BigAutoField(primary_key=True)
    supplier = models.ForeignKey(Supplier, models.RESTRICT, db_column="supplier_id", related_name="purchases")
    purchase_date = models.DateField()
    supplier_reference_no = models.TextField(blank=True, null=True)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "landary_material_purchase"
        ordering = ["-purchase_id"]


class PurchaseDetail(models.Model):
    purchase_det_id = models.BigAutoField(primary_key=True)
    purchase = models.ForeignKey(Purchase, models.CASCADE, db_column="purchase_id", related_name="details")
    material = models.ForeignKey(Material, models.DO_NOTHING, db_column="material_id", db_constraint=False,
                                 related_name="+")
    unit = models.ForeignKey(UNIT, models.DO_NOTHING, db_column="unit_id", db_constraint=False, related_name="+")
    quantity = models.DecimalField(max_digits=10, decimal_places=3)
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    active = models.BooleanField(default=True)
    inst_id = models.BigIntegerField()
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "landary_materials_purchase_details"
        ordering = ["purchase_det_id"]


class MaterialStock(models.Model):
    stock_id = models.BigAutoField(primary_key=True)
    material = models.ForeignKey(Material, models.CASCADE, db_column="material_id", related_name="stock")
    batch_no = models.TextField(default="DEFAULT")
    unit = models.ForeignKey(UNIT, models.DO_NOTHING, db_column="unit_id", db_constraint=False, related_name="+")
    quantity = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    distributed = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    balance = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    active = models.BooleanField(default=True)
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()

    class Meta:
        managed = False
        db_table = "laundary_material_stock"
        unique_together = (("tenant_id", "inst", "material", "batch_no"),)
        ordering = ["material_id"]


class MaterialDistribution(models.Model):
    dist_id = models.BigAutoField(primary_key=True)
    material = models.ForeignKey(Material, models.DO_NOTHING, db_column="material_id", db_constraint=False,
                                 related_name="+")
    unit = models.ForeignKey(UNIT, models.DO_NOTHING, db_column="unit_id", db_constraint=False, related_name="+")
    quantity = models.DecimalField(max_digits=10, decimal_places=3)
    distributed_date = models.DateField()
    active = models.BooleanField(default=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "landary_material_distribution"
        ordering = ["-dist_id"]


class StockTransaction(models.Model):
    stock_txn_id = models.BigAutoField(primary_key=True)
    material = models.ForeignKey(Material, models.DO_NOTHING, db_column="material_id", db_constraint=False,
                                 related_name="+")
    batch_no = models.TextField(default="DEFAULT")
    txn_type = models.TextField()
    quantity = models.DecimalField(max_digits=10, decimal_places=3)
    reference_type = models.TextField()
    reference_id = models.BigIntegerField()
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    user_id = models.BigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "stock_transactions"
        ordering = ["-stock_txn_id"]


class SupplierPayment(models.Model):
    payment_id = models.BigAutoField(primary_key=True)
    supplier = models.ForeignKey(Supplier, models.DO_NOTHING, db_column="supplier_id", db_constraint=False,
                                 related_name="payments")
    purchase = models.ForeignKey(Purchase, models.DO_NOTHING, db_column="purchase_id", db_constraint=False,
                                 blank=True, null=True, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    tran_type = models.TextField()
    tran_reference = models.TextField(blank=True, null=True)
    voucher_no = models.TextField()
    payment_date = models.DateField()
    business_date = models.DateField()
    active = models.BooleanField(default=True)
    inst = models.ForeignKey(INST, models.DO_NOTHING, db_column="inst_id", db_constraint=False, related_name="+")
    tenant_id = models.BigIntegerField()
    created_by = models.BigIntegerField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "supplier_payments"
        ordering = ["-payment_id"]
