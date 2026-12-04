from rest_framework import serializers

from apps.administration.models import Institution
from apps.common.constants import USER_STATUSES, Roles
from apps.common.serializers import ColumnNameModelSerializer

from .models import Role, User
from .services import role_rank


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=256, trim_whitespace=False, style={"input_type": "password"})


class RefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class TokenResponseSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    token_type = serializers.CharField()
    expires_in = serializers.IntegerField()


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False)

    def validate_new_password(self, value):
        if value.isdigit() or value.isalpha():
            raise serializers.ValidationError("Use a mix of letters and numbers.")
        return value


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False)


class RoleSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Role
        fields = "__all__"

    def validate_role_code(self, value):
        return value.strip().upper().replace(" ", "_")


class UserSerializer(ColumnNameModelSerializer):
    """User management. password_hash / reset codes are never exposed."""

    password = serializers.CharField(write_only=True, required=False, min_length=8, max_length=128,
                                     trim_whitespace=False)
    tenant_id = serializers.IntegerField(required=False, allow_null=True)
    inst_id = serializers.IntegerField(required=False)
    role_code = serializers.CharField(source="role.role_code", read_only=True)
    role_description = serializers.CharField(source="role.role_description", read_only=True)
    tenant_name = serializers.CharField(source="tenant.tenant_name", read_only=True, default=None)
    inst_name = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True, default=None)
    driver_name = serializers.CharField(source="driver.driver_name", read_only=True, default=None)
    is_locked = serializers.BooleanField(read_only=True)

    class Meta:
        model = User
        exclude = ["password_hash", "reset_code_hash", "reset_code_expires"]
        read_only_fields = ["failed_attempts", "lockout_until", "created_at", "updated_at"]
        writable_scope_fields = ("tenant_id", "inst_id")

    def get_inst_name(self, obj) -> str | None:
        if not obj.inst_id:
            return "All branches"
        branches = self.context.setdefault("_branch_cache", {})
        if obj.inst_id not in branches:
            branches[obj.inst_id] = Institution.objects.filter(pk=obj.inst_id).values_list("inst_name", flat=True).first()
        return branches[obj.inst_id]

    def validate_status(self, value):
        if value not in USER_STATUSES:
            raise serializers.ValidationError(f"Must be one of {', '.join(USER_STATUSES)}.")
        return value

    def validate(self, attrs):
        actor = self.context["request"].user
        inst = self.instance
        role = attrs.get("role") or (inst.role if inst else None)
        if role is None:
            raise serializers.ValidationError({"role_id": "Role is required."})
        if not self.instance and not attrs.get("password"):
            raise serializers.ValidationError({"password": "Password is required for new users."})

        # Role hierarchy: only assign roles ranked below your own (super admin: any).
        if not actor.is_super_admin and role_rank(role.role_code) <= role_rank(actor.role_code):
            raise serializers.ValidationError({"role_id": "You cannot assign a role equal to or above your own."})

        # Tenant
        tenant_id = attrs.get("tenant_id", inst.tenant_id if inst else None)
        if not actor.is_super_admin:
            tenant_id = actor.tenant_id
        if role.role_code == Roles.SUPER_ADMIN:
            tenant_id = None
        elif not tenant_id:
            raise serializers.ValidationError({"tenant_id": "Tenant is required for this role."})
        attrs["tenant_id"] = tenant_id

        # Branch: tenant-wide roles use 0, branch roles need a branch of the tenant.
        inst_id = attrs.get("inst_id", inst.inst_id if inst else 0) or 0
        if role.role_code in (Roles.SUPER_ADMIN, Roles.TENANT_ADMIN, Roles.CUSTOMER):
            inst_id = 0
        else:
            if actor.branch_id:
                inst_id = actor.branch_id
            if not inst_id:
                raise serializers.ValidationError({"inst_id": "Branch is required for this role."})
            if not Institution.objects.filter(pk=inst_id, tenant_id=tenant_id).exists():
                raise serializers.ValidationError({"inst_id": "Branch does not belong to the tenant."})
        attrs["inst_id"] = inst_id

        customer = attrs.get("customer", inst.customer if inst else None)
        if role.role_code == Roles.CUSTOMER and not customer:
            raise serializers.ValidationError({"customer_id": "Customer users must be linked to a customer."})
        if customer and int(customer.tenant_id) != int(tenant_id or 0):
            raise serializers.ValidationError({"customer_id": "Customer belongs to another tenant."})
        driver = attrs.get("driver", inst.driver if inst else None)
        if role.role_code == Roles.DRIVER and not driver:
            raise serializers.ValidationError({"driver_id": "Driver users must be linked to a driver."})
        if driver and int(driver.tenant_id) != int(tenant_id or 0):
            raise serializers.ValidationError({"driver_id": "Driver belongs to another tenant."})
        return attrs

    def create(self, validated_data):
        from apps.common.hashers import make_password

        password = validated_data.pop("password")
        validated_data["password_hash"] = make_password(password)
        validated_data.setdefault("status", "ACTIVE")
        validated_data.setdefault("failed_attempts", 0)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop("password", None)  # passwords change only via dedicated endpoints
        return super().update(instance, validated_data)


class ProfileSerializer(serializers.ModelSerializer):
    role_code = serializers.CharField(source="role.role_code", read_only=True)
    role_description = serializers.CharField(source="role.role_description", read_only=True)
    tenant_id = serializers.IntegerField(read_only=True)
    tenant_name = serializers.CharField(source="tenant.tenant_name", read_only=True, default=None)
    customer_id = serializers.IntegerField(read_only=True)
    driver_id = serializers.IntegerField(read_only=True)
    branch_id = serializers.IntegerField(read_only=True)
    currency = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["user_id", "username", "user_full_name", "email", "mobile", "address", "inst_id", "branch_id",
                  "tenant_id", "tenant_name", "role_id", "role_code", "role_description", "customer_id",
                  "driver_id", "status", "currency"]
        read_only_fields = ["user_id", "username", "inst_id", "role_id", "status"]

    def get_currency(self, obj) -> str:
        from apps.administration.models import TenantSettings

        if not obj.tenant_id:
            return "QAR"
        return TenantSettings.objects.filter(pk=obj.tenant_id).values_list("currency", flat=True).first() or "QAR"
