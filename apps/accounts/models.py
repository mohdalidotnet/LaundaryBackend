"""Users, roles and refresh tokens – mapped onto existing tables (managed=False)."""
from django.db import models
from django.utils import timezone

from apps.common.constants import Roles


class Role(models.Model):
    role_id = models.BigAutoField(primary_key=True)
    role_code = models.TextField(unique=True)
    role_description = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        managed = False
        db_table = "admn_roles"
        ordering = ["role_id"]

    def __str__(self):
        return self.role_code


class User(models.Model):
    """admn_user_master. inst_id = 0 means 'all branches' (so it is not a foreign key)."""

    user_id = models.BigAutoField(primary_key=True)
    username = models.TextField(unique=True)
    user_full_name = models.TextField()
    password_hash = models.TextField()
    email = models.TextField(blank=True, null=True)
    mobile = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    inst_id = models.BigIntegerField(default=0)
    tenant = models.ForeignKey("administration.Tenant", models.DO_NOTHING, db_column="tenant_id",
                               db_constraint=False, blank=True, null=True, related_name="+")
    role = models.ForeignKey(Role, models.DO_NOTHING, db_column="role_id", db_constraint=False, related_name="users")
    customer = models.ForeignKey("customers.Customer", models.DO_NOTHING, db_column="customer_id",
                                 db_constraint=False, blank=True, null=True, related_name="+")
    driver = models.ForeignKey("operations.Driver", models.DO_NOTHING, db_column="driver_id",
                               db_constraint=False, blank=True, null=True, related_name="+")
    active = models.BooleanField(default=True)
    status = models.TextField(default="ACTIVE")
    failed_attempts = models.IntegerField(default=0)
    lockout_until = models.DateTimeField(blank=True, null=True)
    reset_code_hash = models.TextField(blank=True, null=True)
    reset_code_expires = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = "admn_user_master"
        ordering = ["user_id"]

    def __str__(self):
        return self.username

    # --- DRF / auth integration -------------------------------------------------
    is_authenticated = True
    is_anonymous = False

    @property
    def role_code(self):
        return self.role.role_code if self.role_id else None

    @property
    def is_super_admin(self):
        return self.role_code == Roles.SUPER_ADMIN

    @property
    def is_tenant_admin(self):
        return self.role_code == Roles.TENANT_ADMIN

    @property
    def is_customer(self):
        return self.role_code == Roles.CUSTOMER

    @property
    def is_driver(self):
        return self.role_code == Roles.DRIVER

    @property
    def branch_id(self):
        """Branch the user is pinned to, or None when the user sees all branches."""
        if self.is_super_admin or self.is_tenant_admin or self.is_customer:
            return None
        return self.inst_id or None

    @property
    def is_locked(self):
        return bool(self.lockout_until and self.lockout_until > timezone.now())

    @property
    def can_login(self):
        return self.active and self.status == "ACTIVE"


class RefreshToken(models.Model):
    refresh_token_id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(User, models.DO_NOTHING, db_column="user_id", db_constraint=False,
                             related_name="refresh_tokens")
    token_hash = models.TextField()
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "refresh_tokens"
