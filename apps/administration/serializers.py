from django.db import transaction
from rest_framework import serializers

from apps.common.serializers import ColumnNameModelSerializer

from .models import (
    AuditLog, ExpenseHead, Institution, Module, NotificationLog, PaymentHead, ReceiptHead, Screen, ScreenRoleRight,
    Tenant, TenantSettings, Unit,
)


class TenantSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = TenantSettings
        fields = ["currency", "time_zone", "order_prefix"]
        extra_kwargs = {"order_prefix": {"max_length": 6}}


class TenantSerializer(ColumnNameModelSerializer):
    settings = TenantSettingsSerializer(required=False)
    branch_count = serializers.IntegerField(read_only=True, required=False)

    # Subscription fields can only be changed by the platform super admin.
    SUPER_ONLY = ("subscription_amount", "renew_date", "expiry_date", "active")

    class Meta:
        model = Tenant
        fields = "__all__"
        read_only_fields = ["created_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user = self.context["request"].user
        if not user.is_super_admin:
            for f in self.SUPER_ONLY:
                attrs.pop(f, None)
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        settings_data = validated_data.pop("settings", None) or {}
        tenant = super().create(validated_data)
        prefix = settings_data.get("order_prefix") or "".join(w[0] for w in tenant.tenant_name.split()[:2]).upper()
        TenantSettings.objects.create(tenant=tenant, currency=settings_data.get("currency", "QAR"),
                                      time_zone=settings_data.get("time_zone", "Asia/Qatar"), order_prefix=prefix)
        return tenant

    @transaction.atomic
    def update(self, instance, validated_data):
        settings_data = validated_data.pop("settings", None)
        tenant = super().update(instance, validated_data)
        if settings_data:
            obj, _ = TenantSettings.objects.get_or_create(
                tenant=tenant, defaults={"order_prefix": settings_data.get("order_prefix", "XX")})
            for k, v in settings_data.items():
                setattr(obj, k, v)
            obj.save()
        return tenant


class InstitutionSerializer(ColumnNameModelSerializer):
    tenant_name = serializers.CharField(source="tenant.tenant_name", read_only=True)

    class Meta:
        model = Institution
        fields = "__all__"


class ModuleSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Module
        fields = "__all__"


class ScreenSerializer(ColumnNameModelSerializer):
    mod_name = serializers.CharField(source="mod.mod_name", read_only=True)

    class Meta:
        model = Screen
        fields = "__all__"

    def validate_ui_path(self, value):
        value = value.strip()
        if not value.startswith("/"):
            raise serializers.ValidationError("ui_path must start with '/'.")
        return value


class ScreenRoleRightSerializer(ColumnNameModelSerializer):
    role_code = serializers.CharField(source="role.role_code", read_only=True)
    screen_name = serializers.CharField(source="screen.screen_name", read_only=True)
    ui_path = serializers.CharField(source="screen.ui_path", read_only=True)

    class Meta:
        model = ScreenRoleRight
        fields = "__all__"


class RightsMatrixRowSerializer(serializers.Serializer):
    screen_id = serializers.IntegerField()
    can_view = serializers.BooleanField()
    can_add = serializers.BooleanField()
    can_edit = serializers.BooleanField()
    can_delete = serializers.BooleanField()
    # sub-items (e.g. Analytics -> /reports/<code>) point at their parent screen
    parent_id = serializers.IntegerField(read_only=True, allow_null=True)


class RightsMatrixSerializer(serializers.Serializer):
    role_id = serializers.IntegerField()
    rights = RightsMatrixRowSerializer(many=True)


class AuditLogSerializer(ColumnNameModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True, default=None)

    class Meta:
        model = AuditLog
        fields = "__all__"


class NotificationLogSerializer(ColumnNameModelSerializer):
    class Meta:
        model = NotificationLog
        fields = "__all__"


class UnitSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Unit
        fields = "__all__"


class ExpenseHeadSerializer(ColumnNameModelSerializer):
    class Meta:
        model = ExpenseHead
        fields = "__all__"


class PaymentHeadSerializer(ColumnNameModelSerializer):
    class Meta:
        model = PaymentHead
        fields = "__all__"


class ReceiptHeadSerializer(ColumnNameModelSerializer):
    class Meta:
        model = ReceiptHead
        fields = "__all__"
