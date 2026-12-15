from django.db.models import F, Func, TextField, Value
from rest_framework import serializers

from apps.common.constants import BookingStatus, CustomerNature
from apps.common.serializers import ColumnNameModelSerializer

from .models import Booking, BookingStatusHistory, Customer


def phone_digits(value):
    """A phone number as digits only, so '+965 5555-1234' and '96555551234' count as the same number."""
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def find_duplicate(tenant_id, field, value, exclude_id=None):
    """Another customer of the tenant (active or not) with the same mobile / WhatsApp number, or None."""
    digits = phone_digits(value)
    if not digits:
        return None
    qs = Customer.objects.filter(tenant_id=tenant_id).annotate(
        phone_digits_=Func(F(field), Value(r"\D"), Value(""), Value("g"), function="regexp_replace",
                            output_field=TextField())
    ).filter(phone_digits_=digits)
    if exclude_id:
        qs = qs.exclude(pk=exclude_id)
    return qs.only("customer_id", "customer_name", "active").order_by("customer_id").first()


class CustomerSerializer(ColumnNameModelSerializer):
    default_inst_name = serializers.CharField(source="default_inst.inst_name", read_only=True, default=None)

    class Meta:
        model = Customer
        fields = "__all__"
        read_only_fields = ["user_id"]

    def validate_mobile(self, value):
        value = value.strip()
        digits = value.lstrip("+").replace(" ", "")
        if not digits.isdigit() or not 7 <= len(digits) <= 15:
            raise serializers.ValidationError("Enter a valid mobile number (7-15 digits).")
        return value

    def validate_whatsapp_no(self, value):
        value = (value or "").strip()
        if not value:
            return None
        digits = value.lstrip("+").replace(" ", "")
        if not digits.isdigit() or not 7 <= len(digits) <= 15:
            raise serializers.ValidationError("Enter a valid WhatsApp number (7-15 digits).")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        _, tenant = self._scope()
        errors = {}
        for field, label in (("mobile", "mobile"), ("whatsapp_no", "WhatsApp")):
            if field not in attrs or not attrs[field]:
                continue
            other = find_duplicate(tenant, field, attrs[field], exclude_id=getattr(self.instance, "pk", None))
            if other:
                errors[field] = (f"This {label} number is already registered to {other.customer_name} "
                                 f"(customer #{other.customer_id}{', inactive' if not other.active else ''}).")
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def validate_customer_nature(self, value):
        value = (value or CustomerNature.NORMAL).strip().upper().replace("-", "_").replace(" ", "_")
        if value not in CustomerNature.ALL:
            raise serializers.ValidationError("Must be Normal or House driver.")
        return value

    def validate_customer_name(self, value):
        if len(value.strip()) < 2:
            raise serializers.ValidationError("Name is too short.")
        return value.strip()


class BookingHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingStatusHistory
        fields = ["history_id", "status", "changed_by", "changed_at", "note"]


class BookingSerializer(ColumnNameModelSerializer):
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True)
    customer_mobile = serializers.CharField(source="customer.mobile", read_only=True)
    # the customer's map pin, for the driver's "Map" button
    customer_latitude = serializers.DecimalField(source="customer.latitude", max_digits=10, decimal_places=7, read_only=True, default=None)
    customer_longitude = serializers.DecimalField(source="customer.longitude", max_digits=10, decimal_places=7, read_only=True, default=None)
    inst_name = serializers.CharField(source="inst.inst_name", read_only=True, default=None)
    driver_name = serializers.CharField(source="assigned_driver.driver_name", read_only=True, default=None)
    vehicle_no = serializers.CharField(source="assigned_vehicle.vehicle_no", read_only=True, default=None)
    # saved with "Picked up" in the status history note (see services.pickup_note)
    pickup_given_by = serializers.SerializerMethodField()
    pickup_notes = serializers.SerializerMethodField()

    def _pickup(self, obj):
        if obj.status != BookingStatus.PICKED_UP:
            return None, None
        from .services import parse_pickup_note
        notes = [h.note for h in obj.history.all() if h.status == BookingStatus.PICKED_UP]
        return parse_pickup_note(notes[-1] if notes else None)

    def get_pickup_given_by(self, obj):
        return self._pickup(obj)[0]

    def get_pickup_notes(self, obj):
        return self._pickup(obj)[1]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        parts = ("building_no", "street", "zone")
        if any(p in attrs for p in parts):
            get = lambda p: (attrs[p] if p in attrs else getattr(self.instance, p, None)) or ""  # noqa: E731
            for p in parts:
                if p in attrs:
                    attrs[p] = str(attrs[p]).strip() or None
            text = ", ".join(f"{label} {get(p).strip()}" for p, label in
                             (("building_no", "Building"), ("street", "Street"), ("zone", "Zone")) if get(p).strip())
            if text:
                attrs["pickup_address"] = text
        return attrs

    class Meta:
        model = Booking
        fields = "__all__"
        read_only_fields = ["status", "collected_by", "collected_date", "collected_on", "collected_time",
                            "assigned_date", "assigned_time"]


class BookingStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=BookingStatus.ALL)
    note = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    assigned_driver_id = serializers.IntegerField(required=False, allow_null=True)
    assigned_vehicle_id = serializers.IntegerField(required=False, allow_null=True)
    assigned_date = serializers.DateField(required=False, allow_null=True)
    assigned_time = serializers.TimeField(required=False, allow_null=True)
    # "Picked up": when, and who handed the clothes over
    collected_on = serializers.DateField(required=False, allow_null=True)
    collected_time = serializers.TimeField(required=False, allow_null=True)
    given_by = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=120)
