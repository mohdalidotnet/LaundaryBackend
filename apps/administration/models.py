"""Tenants, branches, menu/RBAC metadata, logs and global masters (managed=False)."""
from django.db import models
from django.utils import timezone


class Tenant(models.Model):
    tenant_id = models.BigAutoField(primary_key=True)
    tenant_name = models.TextField()
    place = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    pobox = models.TextField(blank=True, null=True)
    phone = models.TextField(blank=True, null=True)
    tax_no = models.TextField(blank=True, null=True)
    cr_no = models.TextField(blank=True, null=True)
    email = models.TextField(blank=True, null=True)
    legal_name = models.TextField(blank=True, null=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    subscription_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    renew_date = models.DateField(blank=True, null=True)
    expiry_date = models.DateField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "admn_tenant_master"
        ordering = ["tenant_id"]

    def __str__(self):
        return self.tenant_name


class TenantSettings(models.Model):
    tenant = models.OneToOneField(Tenant, models.DO_NOTHING, db_column="tenant_id", primary_key=True,
                                  db_constraint=False, related_name="settings")
    currency = models.TextField(default="QAR")
    time_zone = models.TextField(default="Asia/Qatar")
    order_prefix = models.TextField()

    class Meta:
        managed = False
        db_table = "tenant_settings"


class Institution(models.Model):
    """admn_instn_master – a branch of a tenant."""

    inst_id = models.BigAutoField(primary_key=True)
    inst_name = models.TextField()
    tenant = models.ForeignKey(Tenant, models.RESTRICT, db_column="tenant_id", related_name="branches")
    address = models.TextField(blank=True, null=True)
    pobox = models.TextField(blank=True, null=True)
    phone1 = models.TextField(blank=True, null=True)
    mobile = models.TextField(blank=True, null=True)
    tax_no = models.TextField(blank=True, null=True)
    cr_no = models.TextField(blank=True, null=True)
    email = models.TextField(blank=True, null=True)
    contact_person = models.TextField(blank=True, null=True)
    contact_number = models.TextField(blank=True, null=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    latitude = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "admn_instn_master"
        ordering = ["inst_id"]

    def __str__(self):
        return self.inst_name


class Module(models.Model):
    mod_id = models.BigAutoField(primary_key=True)
    mod_name = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "admn_modules"
        ordering = ["mod_id"]

    def __str__(self):
        return self.mod_name


class Screen(models.Model):
    screen_id = models.BigAutoField(primary_key=True)
    screen_name = models.TextField()
    ui_path = models.TextField(unique=True)
    mod = models.ForeignKey(Module, models.DO_NOTHING, db_column="mod_id", db_constraint=False, related_name="screens")
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "admn_screen_path_settings"
        ordering = ["mod_id", "screen_id"]

    def __str__(self):
        return self.ui_path


class ScreenRoleRight(models.Model):
    screen_role_id = models.BigAutoField(primary_key=True)
    role = models.ForeignKey("accounts.Role", models.DO_NOTHING, db_column="role_id", db_constraint=False,
                             related_name="screen_rights")
    screen = models.ForeignKey(Screen, models.RESTRICT, db_column="screen_id", related_name="role_rights")
    can_add = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_view = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "admn_screen_role_rights"
        unique_together = (("role", "screen"),)


class AuditLog(models.Model):
    audit_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField(blank=True, null=True)
    inst_id = models.BigIntegerField(blank=True, null=True)
    user = models.ForeignKey("accounts.User", models.DO_NOTHING, db_column="user_id", db_constraint=False,
                             related_name="+")
    action = models.TextField()
    entity_name = models.TextField()
    entity_id = models.TextField()
    details = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "audit_logs"
        ordering = ["-audit_id"]


class NotificationLog(models.Model):
    notification_id = models.BigAutoField(primary_key=True)
    tenant_id = models.BigIntegerField(blank=True, null=True)
    channel = models.TextField()
    event_name = models.TextField()
    recipient = models.TextField()
    message = models.TextField()
    status = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "notification_logs"
        ordering = ["-notification_id"]


class Unit(models.Model):
    unit_id = models.BigAutoField(primary_key=True)
    unit_name = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "units"
        ordering = ["unit_id"]


class ExpenseHead(models.Model):
    expense_head_id = models.BigAutoField(primary_key=True)
    expense_code = models.TextField()
    expense_desc = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "expense_heads"
        ordering = ["expense_head_id"]


class PaymentHead(models.Model):
    payment_head_id = models.BigAutoField(primary_key=True)
    payment_code = models.TextField()
    payment_desc = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "payment_heads"
        ordering = ["payment_head_id"]


class ReceiptHead(models.Model):
    receipt_head_id = models.BigAutoField(primary_key=True)
    receipt_code = models.TextField()
    receipt_desc = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "receipt_heads"
        ordering = ["receipt_head_id"]
