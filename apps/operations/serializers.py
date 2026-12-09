from decimal import Decimal

from rest_framework import serializers

from apps.common.constants import PAYMENT_MODES, SERVICE_MODES, TRAN_TYPES, DeliveryStatus, OrderStatus
from apps.common.serializers import ColumnNameModelSerializer

from .models import (
    Collection, CustomerInvoice, DailyExpense, DriverCommission, DailyPayment, DailyReceipt, Delivery, DeliveryStatusHistory, Driver, Item,
    ItemServicePrice, Material, MaterialDistribution, MaterialStock, Order, OrderDetail, OrderStatusHistory, Purchase,
    PurchaseDetail, ServiceType, StockTransaction, Supplier, SupplierPayment, Vehicle,
)

INST_NAME = {"source": "inst.inst_name", "read_only": True, "default": None}


def positive(value):
    if value is None or Decimal(value) <= 0:
        raise serializers.ValidationError("Must be greater than zero.")
    return value


def non_negative(value):
    if value is not None and Decimal(value) < 0:
        raise serializers.ValidationError("Cannot be negative.")
    return value


def percent(value):
    if value is not None and not 0 <= Decimal(value) <= 100:
        raise serializers.ValidationError("Must be between 0 and 100.")
    return value


# ------------------------------------------------------------------ catalog
class ItemSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Item
        fields = "__all__"
        validators = []  # (tenant_id, item_code) uniqueness checked below – tenant_id is server-managed
        # empty item_code on a new item = numbered automatically (ItemViewSet.perform_create)
        extra_kwargs = {"item_code": {"required": False, "allow_blank": True}}

    def validate_item_code(self, value):
        value = (value or "").strip().upper()
        if not value:
            if self.instance:
                raise serializers.ValidationError("Item code cannot be empty.")
            return value
        tenant = self._scope()[1]
        qs = Item.objects.filter(tenant_id=tenant, item_code=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Item code already exists.")
        return value

    validate_cost = staticmethod(non_negative)
    validate_tax_percent = staticmethod(percent)

    ICON_TYPES = ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,",
                  "data:image/gif;base64,")
    ICON_MAX = 120_000  # characters of a data URL (~90 KB picture); the apps shrink pictures to 160 px first

    def validate_icon(self, value):
        value = (value or "").strip() or None
        if value is None:
            return None
        if value.startswith("data:"):
            if not value.startswith(self.ICON_TYPES):
                raise serializers.ValidationError("The picture must be PNG, JPEG, WEBP or GIF.")
            if len(value) > self.ICON_MAX:
                raise serializers.ValidationError("The picture is too large: use a smaller image.")
            return value
        if len(value) > 16:
            raise serializers.ValidationError("Use an emoji or a small picture as the icon.")
        return value

    def validate_show_order(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Cannot be negative.")
        return value


class LocalNameSerializer(serializers.Serializer):
    names = serializers.ListField(child=serializers.CharField(max_length=200), min_length=1, max_length=500)


class ServiceTypeSerializer(ColumnNameModelSerializer):
    class Meta:
        model = ServiceType
        fields = "__all__"

    validate_extra_percent = staticmethod(percent)
    validate_reduction_percent = staticmethod(percent)

    def validate_show_order(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Cannot be negative.")
        return value


class ItemServicePriceSerializer(ColumnNameModelSerializer):
    item_name = serializers.CharField(source="item.item_name", read_only=True)
    item_code = serializers.CharField(source="item.item_code", read_only=True)
    service_name = serializers.CharField(source="service.service_type_name", read_only=True)

    class Meta:
        model = ItemServicePrice
        fields = "__all__"
        validators = []

    validate_rate = staticmethod(non_negative)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        tenant = self._scope()[1]
        item = attrs.get("item", getattr(self.instance, "item", None))
        service = attrs.get("service", getattr(self.instance, "service", None))
        qs = ItemServicePrice.objects.filter(tenant_id=tenant, item=item, service=service)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A rate for this item and service already exists.")
        rate = attrs.get("rate", getattr(self.instance, "rate", None))
        active = attrs.get("active", getattr(self.instance, "active", True))
        if active and rate is not None and rate <= 0 and item is not None and not item.dynamic_price:
            raise serializers.ValidationError({"rate": "The rate must be more than 0. Rate 0 is allowed only for "
                                                       "items marked Dynamic price."})
        return attrs


class PriceUpsertSerializer(serializers.Serializer):
    item_id = serializers.IntegerField()
    service_id = serializers.IntegerField()
    rate = serializers.DecimalField(max_digits=12, decimal_places=2, validators=[non_negative])
    active = serializers.BooleanField(default=True)


# ------------------------------------------------------------------ fleet
class DriverSerializer(ColumnNameModelSerializer):
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = Driver
        fields = "__all__"


class VehicleSerializer(ColumnNameModelSerializer):
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = Vehicle
        fields = "__all__"


# ------------------------------------------------------------------ orders
class OrderDetailSerializer(ColumnNameModelSerializer):
    # names are read from the item / service tables (the line no longer stores them)
    item_name = serializers.CharField(source="item.item_name", read_only=True, default=None)
    item_local_name = serializers.CharField(source="item.local_name", read_only=True, default=None)
    service_name = serializers.CharField(source="service_type.service_type_name", read_only=True, default=None)

    class Meta:
        model = OrderDetail
        fields = "__all__"


class OrderHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderStatusHistory
        fields = ["history_id", "status", "changed_by", "changed_at", "note"]


class CollectionSerializer(ColumnNameModelSerializer):
    order_no = serializers.CharField(source="order.order_no", read_only=True)
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True, default=None)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = Collection
        fields = "__all__"


class DeliveryHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryStatusHistory
        fields = ["history_id", "status", "changed_by", "changed_at", "note"]


class DeliverySerializer(ColumnNameModelSerializer):
    order_no = serializers.CharField(source="order.order_no", read_only=True)
    customer_name = serializers.CharField(source="order.customer.customer_name", read_only=True)
    driver_name = serializers.CharField(source="driver.driver_name", read_only=True, default=None)
    vehicle_no = serializers.CharField(source="vehicle.vehicle_no", read_only=True, default=None)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = Delivery
        fields = "__all__"


class CustomerInvoiceSerializer(ColumnNameModelSerializer):
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True)
    customer_mobile = serializers.CharField(source="customer.mobile", read_only=True)
    order_no = serializers.CharField(source="order.order_no", read_only=True)
    order_status = serializers.CharField(source="order.status", read_only=True)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = CustomerInvoice
        fields = "__all__"


class CustomerCollectSerializer(serializers.Serializer):
    customer_id = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"))
    # discount given with the payment, spread over the invoices after the money (customer_collection.discount_amount)
    discount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False,
                                        default=Decimal("0"))
    tran_type = serializers.ChoiceField(choices=PAYMENT_MODES, default="CASH")
    tran_ref = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    invoice_ids = serializers.ListField(child=serializers.IntegerField(), required=False, allow_empty=True)
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=80)

    def validate(self, attrs):
        if (attrs.get("amount") or 0) + (attrs.get("discount") or 0) <= 0:
            raise serializers.ValidationError({"amount": "Enter an amount or a discount."})
        return attrs


class DriverCommissionSerializer(ColumnNameModelSerializer):
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True)
    customer_mobile = serializers.CharField(source="customer.mobile", read_only=True)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = DriverCommission
        fields = "__all__"


class DriverCommissionCreateSerializer(serializers.Serializer):
    customer_id = serializers.IntegerField()
    upto_order_id = serializers.IntegerField(required=False, allow_null=True)
    commission_percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True,
                                                  validators=[percent])
    commission_amount = serializers.DecimalField(max_digits=12, decimal_places=2, validators=[positive])
    commission_date = serializers.DateField(required=False, allow_null=True)
    tran_type = serializers.ChoiceField(choices=PAYMENT_MODES, default="CASH")
    tran_ref = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class OrderListSerializer(ColumnNameModelSerializer):
    customer_name = serializers.CharField(source="customer.customer_name", read_only=True)
    customer_mobile = serializers.CharField(source="customer.mobile", read_only=True)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = Order
        fields = "__all__"


class OrderDetailViewSerializer(OrderListSerializer):
    details = OrderDetailSerializer(many=True, read_only=True)
    credit_invoice = serializers.SerializerMethodField()

    def get_credit_invoice(self, obj):
        inv = CustomerInvoice.objects.filter(order_id=obj.pk, active=True).first()
        return None if inv is None else {"invoice_id": inv.invoice_id, "invoice_no": inv.invoice_no,
                                         "invoice_amount": inv.invoice_amount, "balance": inv.balance,
                                         "status": inv.status}

    previous_unpaid = serializers.SerializerMethodField()

    def get_previous_unpaid(self, obj):
        """The customer's earlier unpaid orders (as on the receipt): {count, total, orders: [...]}."""
        from .reports.receipt import previous_unpaid
        prev = previous_unpaid(obj)
        return {"count": len(prev), "total": sum((o.balance for o in prev), Decimal(0)),
                "orders": [{"order_id": o.order_id, "order_no": o.order_no, "order_date": o.order_date,
                            "balance": o.balance} for o in prev]}
    history = OrderHistorySerializer(many=True, read_only=True)
    collections = CollectionSerializer(many=True, read_only=True)
    deliveries = DeliverySerializer(many=True, read_only=True)


class OrderLineInputSerializer(serializers.Serializer):
    item_id = serializers.IntegerField()
    service_type_id = serializers.IntegerField()
    nos = serializers.DecimalField(max_digits=10, decimal_places=3, validators=[positive])
    # rate typed at the counter: used only for items marked Dynamic price (others always take the price list rate)
    rate = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True,
                                    validators=[non_negative])


class PaymentInputSerializer(serializers.Serializer):
    # amount received; 0 is allowed when only a discount is given
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"))
    # discount given with this payment (saved in customer_collection.discount_amount)
    discount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False,
                                        default=Decimal("0"))
    # money received; Credit is chosen on the collection screens (PutOnCreditSerializer)
    tran_type = serializers.ChoiceField(choices=PAYMENT_MODES, default="CASH")
    tran_ref = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=100)

    def validate(self, attrs):
        if (attrs.get("amount") or 0) + (attrs.get("discount") or 0) <= 0:
            raise serializers.ValidationError({"amount": "Enter an amount or a discount."})
        return attrs


class OrderCreateSerializer(serializers.Serializer):
    customer_id = serializers.IntegerField()
    inst_id = serializers.IntegerField(required=False)
    tenant_id = serializers.IntegerField(required=False)
    booking_id = serializers.IntegerField(required=False, allow_null=True)
    order_date = serializers.DateField(required=False)
    service_mode = serializers.ChoiceField(choices=SERVICE_MODES, default="WALK_IN")
    delivery_on = serializers.DateField(required=False, allow_null=True)
    idempotency_key = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=100)
    items = OrderLineInputSerializer(many=True)
    payment = PaymentInputSerializer(required=False, allow_null=True)

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("Add at least one item.")
        return value


class OrderUpdateSerializer(serializers.Serializer):
    items = OrderLineInputSerializer(many=True)
    delivery_on = serializers.DateField(required=False, allow_null=True)


class OrderStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=OrderStatus.ALL)
    note = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class OrderBulkStatusSerializer(serializers.Serializer):
    order_ids = serializers.ListField(child=serializers.IntegerField(min_value=1), min_length=1, max_length=200)
    status = serializers.ChoiceField(choices=OrderStatus.ALL)
    note = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class CollectionCreateSerializer(PaymentInputSerializer):
    order_id = serializers.IntegerField()


class PutOnCreditSerializer(serializers.Serializer):
    """Collection screens: the customer does not pay now – the order's balance goes on their account."""
    order_id = serializers.IntegerField(required=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class DeliveryCreateSerializer(serializers.Serializer):
    order_id = serializers.IntegerField()
    driver_id = serializers.IntegerField(required=False, allow_null=True)
    vehicle_id = serializers.IntegerField(required=False, allow_null=True)
    delivery_status = serializers.ChoiceField(choices=DeliveryStatus.ALL, default=DeliveryStatus.DELIVERED)
    received_by_name = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    # given to a driver: when it was assigned (defaults to now)
    assigned_date = serializers.DateField(required=False, allow_null=True)
    assigned_time = serializers.TimeField(required=False, allow_null=True)


class DeliveryStatusSerializer(serializers.Serializer):
    delivery_status = serializers.ChoiceField(choices=DeliveryStatus.ALL)
    note = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    received_by_name = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=120)
    # when it was handed over, with the user's time-zone offset (e.g. 2026-12-02T22:10:00+05:30)
    delivered_at = serializers.DateTimeField(required=False, allow_null=True)

    def validate(self, data):
        if data["delivery_status"] == DeliveryStatus.DELIVERED:
            missing = {}
            if not (data.get("received_by_name") or "").strip():
                missing["received_by_name"] = "Enter who received the order."
            if not data.get("delivered_at"):
                missing["delivered_at"] = "Enter the delivered date and time."
            if missing:
                raise serializers.ValidationError(missing)
        return data


# ------------------------------------------------------------------ inventory
class MaterialSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Material
        fields = "__all__"


class SupplierSerializer(ColumnNameModelSerializer):
    class Meta:
        model = Supplier
        fields = "__all__"


class PurchaseDetailSerializer(ColumnNameModelSerializer):
    material_name = serializers.CharField(source="material.material_name", read_only=True)
    unit_name = serializers.CharField(source="unit.unit_name", read_only=True)

    class Meta:
        model = PurchaseDetail
        fields = "__all__"


class PurchaseSerializer(ColumnNameModelSerializer):
    supplier_name = serializers.CharField(source="supplier.supplier_name", read_only=True)
    inst_name = serializers.CharField(**INST_NAME)
    details = PurchaseDetailSerializer(many=True, read_only=True)

    class Meta:
        model = Purchase
        fields = "__all__"


class PurchaseLineInputSerializer(serializers.Serializer):
    material_id = serializers.IntegerField()
    unit_id = serializers.IntegerField()
    quantity = serializers.DecimalField(max_digits=10, decimal_places=3, validators=[positive])
    rate = serializers.DecimalField(max_digits=12, decimal_places=2, validators=[non_negative])


class PurchaseCreateSerializer(serializers.Serializer):
    supplier_id = serializers.IntegerField()
    inst_id = serializers.IntegerField(required=False)
    tenant_id = serializers.IntegerField(required=False)
    purchase_date = serializers.DateField()
    supplier_reference_no = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    details = PurchaseLineInputSerializer(many=True)

    def validate_details(self, value):
        if not value:
            raise serializers.ValidationError("Add at least one material line.")
        return value


class StockSerializer(ColumnNameModelSerializer):
    material_name = serializers.CharField(source="material.material_name", read_only=True)
    unit_name = serializers.CharField(source="unit.unit_name", read_only=True, default=None)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = MaterialStock
        fields = "__all__"


class DistributionSerializer(ColumnNameModelSerializer):
    material_name = serializers.CharField(source="material.material_name", read_only=True)
    unit_name = serializers.CharField(source="unit.unit_name", read_only=True, default=None)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = MaterialDistribution
        fields = "__all__"

    validate_quantity = staticmethod(positive)


class StockTransactionSerializer(ColumnNameModelSerializer):
    material_name = serializers.CharField(source="material.material_name", read_only=True, default=None)

    class Meta:
        model = StockTransaction
        fields = "__all__"


class SupplierPaymentSerializer(ColumnNameModelSerializer):
    supplier_name = serializers.CharField(source="supplier.supplier_name", read_only=True, default=None)
    supplier_reference_no = serializers.CharField(source="purchase.supplier_reference_no", read_only=True, default=None)
    inst_name = serializers.CharField(**INST_NAME)

    class Meta:
        model = SupplierPayment
        fields = "__all__"
        read_only_fields = ["voucher_no", "business_date"]

    validate_amount = staticmethod(positive)

    def validate_tran_type(self, value):
        # money paid out: CREDIT is not a payment
        if value not in PAYMENT_MODES:
            raise serializers.ValidationError(f"Must be one of {', '.join(PAYMENT_MODES)}.")
        return value


class BillAllocationSerializer(serializers.Serializer):
    purchase_id = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)


class SupplierBillPaymentSerializer(serializers.Serializer):
    """Pay several bills of one supplier in one voucher."""
    supplier_id = serializers.IntegerField()
    bills = BillAllocationSerializer(many=True, allow_empty=False)
    tran_type = serializers.ChoiceField(choices=PAYMENT_MODES, default="CASH")
    tran_reference = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    payment_date = serializers.DateField(required=False, allow_null=True)


# ------------------------------------------------------------------ finance
class _CashBookSerializer(ColumnNameModelSerializer):
    inst_name = serializers.CharField(**INST_NAME)

    validate_amount = staticmethod(positive)

    def validate_tran_type(self, value):
        if value not in TRAN_TYPES:
            raise serializers.ValidationError(f"Must be one of {', '.join(TRAN_TYPES)}.")
        return value


class DailyExpenseSerializer(_CashBookSerializer):
    expense_head_desc = serializers.CharField(source="expense_head.expense_desc", read_only=True)

    class Meta:
        model = DailyExpense
        fields = "__all__"
        read_only_fields = ["voucher_no", "business_date"]


class DailyPaymentSerializer(_CashBookSerializer):
    payment_head_desc = serializers.CharField(source="payment_head.payment_desc", read_only=True)

    class Meta:
        model = DailyPayment
        fields = "__all__"
        read_only_fields = ["voucher_no", "business_date"]


class DailyReceiptSerializer(_CashBookSerializer):
    receipt_head_desc = serializers.CharField(source="receipt_head.receipt_desc", read_only=True)

    class Meta:
        model = DailyReceipt
        fields = "__all__"
        read_only_fields = ["receipt_no", "business_date"]
