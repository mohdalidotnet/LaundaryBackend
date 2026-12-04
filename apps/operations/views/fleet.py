from apps.common.viewsets import ScopedModelViewSet

from .. import serializers as s
from ..models import Driver, Vehicle


class DriverViewSet(ScopedModelViewSet):
    queryset = Driver.objects.select_related("inst")
    serializer_class = s.DriverSerializer
    screen_path = "/drivers"
    inst_field = "inst_id"
    audit_entity = "driver"
    audit_label_field = "driver_name"
    search_fields = ["driver_name", "driver_mob", "driver_email"]
    filter_columns = ["active"]


class VehicleViewSet(ScopedModelViewSet):
    queryset = Vehicle.objects.select_related("inst")
    serializer_class = s.VehicleSerializer
    screen_path = "/vehicles"
    inst_field = "inst_id"
    audit_entity = "vehicle"
    audit_label_field = "vehicle_no"
    search_fields = ["vehicle_name", "vehicle_no", "model_no"]
    filter_columns = ["active"]
