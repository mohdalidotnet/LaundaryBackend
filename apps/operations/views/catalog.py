from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.common.audit import write_audit
from apps.common.tenancy import resolve_tenant_id
from apps.common.viewsets import ScopedModelViewSet

from apps.administration.models import Institution

from .. import serializers as s
from ..services.local_names import local_name
from ..models import Item, ItemServicePrice, ServiceType


class BranchCatalogMixin:
    """laundary_item / service_types have no inst_id: a tenant's catalog is shared by all of its branches.
    ?inst_id=<branch> therefore shows the catalog of that branch's tenant (tenant scoping still applies)."""

    def get_queryset(self):
        qs = super().get_queryset()
        inst_id = self.request.query_params.get("inst_id")
        if inst_id:
            if not str(inst_id).isdigit():
                raise ValidationError({"inst_id": "Must be a number."})
            tenant_id = Institution.objects.filter(pk=inst_id).values_list("tenant_id", flat=True).first()
            qs = qs.filter(tenant_id=tenant_id) if tenant_id else qs.none()
        return qs


def next_item_code(tenant_id) -> str:
    """Next free item code of a tenant: highest numeric code + 1 (codes such as SHIRT are skipped)."""
    codes = set(Item.objects.filter(tenant_id=tenant_id).values_list("item_code", flat=True))
    n = max((int(c) for c in codes if c and c.isdigit()), default=100) + 1
    while str(n) in codes:
        n += 1
    return str(n)


class ItemViewSet(BranchCatalogMixin, ScopedModelViewSet):
    queryset = Item.objects.all()
    serializer_class = s.ItemSerializer
    screen_path = "/catalog"
    audit_entity = "item"
    audit_label_field = "item_name"
    search_fields = ["item_code", "item_name", "local_name"]
    filter_columns = ["active"]
    ordering_fields = ["item_id", "item_code", "item_name", "cost", "show_order"]
    screen_actions = {"local_names": "view", "fill_local_names": "edit"}

    def perform_create(self, serializer):
        tenant_id = resolve_tenant_id(self.request.user, self.request.data.get("tenant_id"))
        # new items go to the end of the sale screen unless an order is given
        if not serializer.validated_data.get("show_order"):
            last = Item.objects.filter(tenant_id=tenant_id).order_by("-show_order").values_list(
                "show_order", flat=True).first() or 0
            serializer.validated_data["show_order"] = last + 10
        # no item code entered: the next number after the tenant's highest numeric code
        if not serializer.validated_data.get("item_code"):
            serializer.validated_data["item_code"] = next_item_code(tenant_id)
        super().perform_create(serializer)

    @extend_schema(request=s.LocalNameSerializer, responses=dict)
    @action(detail=False, methods=["post"], url_path="local-names")
    def local_names(self, request):
        """Suggested local (Arabic) names for item names: {"names": [...]} -> {"Shirt": "قميص", …}."""
        data = s.LocalNameSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return Response({n: local_name(n) for n in data.validated_data["names"]})

    @action(detail=False, methods=["post"], url_path="fill-local-names")
    @transaction.atomic
    def fill_local_names(self, request):
        """Fill the local name of every item that has none (existing local names are kept)."""
        updated = []
        for item in self.get_queryset().filter(Q(local_name__isnull=True) | Q(local_name="")):
            item.local_name = local_name(item.item_name)
            if item.local_name:
                item.save(update_fields=["local_name"])
                updated.append({"item_id": item.item_id, "item_name": item.item_name, "local_name": item.local_name})
        write_audit(request.user, "UPDATE", "item", 0, f"Local names filled for {len(updated)} items",
                    tenant_id=request.user.tenant_id)
        return Response({"updated": updated})


class ServiceTypeViewSet(BranchCatalogMixin, ScopedModelViewSet):
    queryset = ServiceType.objects.all()
    serializer_class = s.ServiceTypeSerializer
    screen_path = "/catalog"
    audit_entity = "service_type"
    audit_label_field = "service_type_name"
    search_fields = ["service_type_name", "service_local_name"]
    filter_columns = ["active"]
    ordering_fields = ["service_type_id", "service_type_name", "show_order"]

    def perform_create(self, serializer):
        # new services go after the others unless an order is given
        if not serializer.validated_data.get("show_order"):
            tenant_id = resolve_tenant_id(self.request.user, self.request.data.get("tenant_id"))
            last = ServiceType.objects.filter(tenant_id=tenant_id).order_by("-show_order").values_list(
                "show_order", flat=True).first() or 0
            serializer.validated_data["show_order"] = last + 10
        super().perform_create(serializer)


class ItemServicePriceViewSet(ScopedModelViewSet):
    queryset = ItemServicePrice.objects.select_related("item", "service")
    serializer_class = s.ItemServicePriceSerializer
    audit_entity = "item_service_price"
    audit_label_field = "rate"
    search_fields = ["item__item_name", "item__item_code", "service__service_type_name"]
    filter_columns = ["item_id", "service_id", "active"]
    ordering_fields = ["price_id", "rate", "item__item_name"]
    screen_actions = {"matrix": "view", "upsert": "edit"}

    @property
    def screen_path(self):
        # The order screen needs read access to rates to price new orders.
        return ("/prices", "/orders") if getattr(self, "action", None) == "matrix" else "/prices"

    @action(detail=False, methods=["get"])
    def matrix(self, request):
        """Items x service types grid with the configured rate per cell (null = not offered)."""
        user = request.user
        tenant_id = int(request.query_params.get("tenant_id") or 0) if user.is_super_admin else user.tenant_id
        if not tenant_id:
            raise ValidationError({"tenant_id": "tenant_id is required."})
        items = list(Item.objects.filter(tenant_id=tenant_id, active=True).order_by("show_order", "item_name").values(
            "item_id", "item_code", "item_name", "local_name", "tax_percent", "show_order", "icon", "dynamic_price", "dynamic_sized"))
        services = list(ServiceType.objects.filter(tenant_id=tenant_id, active=True).order_by(
            "show_order", "service_type_name").values(
            "service_type_id", "service_type_name", "service_local_name", "extra_percent", "reduction_percent",
            "show_order"))
        rates = {f"{p.item_id}-{p.service_id}": {"price_id": p.price_id, "rate": p.rate, "active": p.active}
                 for p in ItemServicePrice.objects.filter(tenant_id=tenant_id)}
        return Response({"tenant_id": tenant_id, "items": items, "services": services, "rates": rates})

    @extend_schema(request=s.PriceUpsertSerializer(many=True), responses=s.ItemServicePriceSerializer(many=True))
    @action(detail=False, methods=["post"])
    @transaction.atomic
    def upsert(self, request):
        """Save one or many (item, service) rates – insert or update, like the existing 'SAVE' action."""
        user = request.user
        tenant_id = resolve_tenant_id(user, request.query_params.get("tenant_id"))
        rows = s.PriceUpsertSerializer(data=request.data if isinstance(request.data, list) else [request.data],
                                       many=True)
        rows.is_valid(raise_exception=True)
        saved = []
        for row in rows.validated_data:
            item = Item.objects.filter(pk=row["item_id"], tenant_id=tenant_id).first()
            service = ServiceType.objects.filter(pk=row["service_id"], tenant_id=tenant_id).first()
            if not item or not service:
                raise ValidationError({"item_id": f"Unknown item/service {row['item_id']}-{row['service_id']}."})
            if row["active"] and row["rate"] <= 0 and not item.dynamic_price:
                raise ValidationError({"rate": f"{item.item_name} / {service.service_type_name}: the rate must be more than "
                                               f"0. Rate 0 is allowed only for items marked Dynamic price."})
            obj, _ = ItemServicePrice.objects.update_or_create(
                tenant_id=tenant_id, item=item, service=service,
                defaults={"rate": row["rate"], "active": row["active"]})
            write_audit(user, "SAVE", "item_service_price", f"{item.item_id}-{service.service_type_id}", row["rate"],
                        tenant_id=tenant_id)
            saved.append(obj)
        return Response(s.ItemServicePriceSerializer(saved, many=True, context={"request": request}).data)
