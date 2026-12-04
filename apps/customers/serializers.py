from rest_framework import serializers

from apps.common.constants import BookingStatus
from apps.common.serializers import ColumnNameModelSerializer

from .models import Booking, BookingStatusHistory, Customer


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
