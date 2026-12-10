from django.db import models


class Item(models.Model):
    item_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField()
    item_code = models.TextField()
    item_name = models.TextField()
    local_name = models.TextField(blank=True, null=True)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    # added by `manage.py add_counter_features`: display order on the sale screen, and a small icon
    # (an emoji, or a data:image/… picture of at most a few KB)
    show_order = models.IntegerField(default=0)
    icon = models.TextField(blank=True, null=True)
    # dynamic price: the price list rate may be 0, and the counter types the rate on the sale
    dynamic_price = models.BooleanField(default=False)
    # dynamic sized: the quantity on the sale may have decimals (e.g. 1.5 m of carpet); otherwise whole numbers only
    dynamic_sized = models.BooleanField(default=False)

    class Meta:
        managed = False
        db_table = "laundary_item"
        unique_together = (("tenant_id", "item_code"),)
        ordering = ["show_order", "item_name"]

    def __str__(self):
        return self.item_name


class ServiceType(models.Model):
    service_type_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField()
    service_type_name = models.TextField()
    extra_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    reduction_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    active = models.BooleanField(default=True)
    service_local_name = models.TextField(blank=True, null=True)
    # added by `manage.py add_counter_features`: order of the services on the sale and price screens
    show_order = models.IntegerField(default=0)

    class Meta:
        managed = False
        db_table = "service_types"
        ordering = ["show_order", "service_type_name"]

    def __str__(self):
        return self.service_type_name


class ItemServicePrice(models.Model):
    price_id = models.BigAutoField(primary_key=True)
    item = models.ForeignKey(Item, models.RESTRICT, db_column="item_id", related_name="prices")
    service = models.ForeignKey(ServiceType, models.RESTRICT, db_column="service_id", related_name="prices")
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    tenant_id = models.BigIntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "landary_item_service_price"
        unique_together = (("tenant_id", "item", "service"),)
        ordering = ["item_id", "service_id"]
